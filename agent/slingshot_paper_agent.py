"""Durable SOXL paper simulator. No broker, order API, or messaging imports.

Completed session bars are frozen in SQLite. Replaying the same frozen
history and the same flat starting point makes restarts and repeated polls
idempotent. The ledger and summary commit in the same transaction as new bars.
"""
from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import hashlib
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from run_slingshot_backtest import simulate
from strategy.slingshot_strategy import SlingShotConfig, SlingShotStrategy

OHLCV = ['time', 'open', 'high', 'low', 'close', 'volume']
READY = ['rsi_sig2', 'rsi_sig6', 'k2', 'k6', 'ursi_sig2', 'ursi_sig6', 'sentiment']


@contextmanager
def exclusive_session(state_dir):
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'paper.lock').open('a') as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Another SlingShot paper runner owns this state directory') from exc
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


MARKET_HOURS = {'regular_hours': 'regular', 'all_day_hours': '24_5'}


def session_mask(times, market_hours):
    if market_hours not in MARKET_HOURS:
        raise ValueError('Unsupported SlingShot market hours')
    local = times.dt.tz_convert('America/New_York')
    day = local.dt.dayofweek
    minutes = local.dt.hour * 60 + local.dt.minute
    if market_hours == 'regular_hours':
        return (day < 5) & (minutes >= 570) & (minutes < 960)
    return (day < 4) | ((day == 4) & (minutes < 1200)) | ((day == 6) & (minutes >= 1200))


def confirmed_session_bars(frame, as_of, market_hours='regular_hours'):
    cutoff = pd.Timestamp(as_of)
    if cutoff.tzinfo is None:
        raise ValueError('as_of must be timezone-aware')
    if not set(OHLCV).issubset(frame.columns):
        raise ValueError('Input must contain time and OHLCV columns')
    bars = frame[OHLCV].copy()
    times = pd.to_datetime(bars.time)
    if times.dt.tz is None:
        raise ValueError('Bar timestamps must be timezone-aware')
    bars['time'] = times.dt.tz_convert('UTC')
    bars = bars.loc[bars.time + pd.Timedelta(minutes=15) <= cutoff]
    bars = bars.loc[session_mask(bars.time, market_hours)].copy()
    if bars.empty:
        return bars.reset_index(drop=True)
    if ((bars.time.dt.minute % 15 != 0) | (bars.time.dt.second != 0) | (bars.time.dt.microsecond != 0)).any():
        raise ValueError('Expected 15-minute opening timestamps')
    for name in OHLCV[1:]:
        bars[name] = pd.to_numeric(bars[name], errors='raise')
    numbers = bars[OHLCV[1:]].to_numpy(dtype=float)
    if not np.isfinite(numbers).all() or (bars[['open', 'high', 'low', 'close']] <= 0).any().any():
        raise ValueError('OHLC prices must be finite and positive; volume must be finite')
    if (bars.volume < 0).any() or (bars.high < bars[['open', 'low', 'close']].max(axis=1)).any() or (bars.low > bars[['open', 'high', 'close']].min(axis=1)).any():
        raise ValueError('Invalid OHLC ranges or negative volume')
    if bars.time.duplicated().any():
        raise ValueError('Duplicate bars in input')
    return bars.sort_values('time').reset_index(drop=True)


def add_session_buckets(bars, market_hours='regular_hours'):
    bars = bars.copy()
    local = bars.time.dt.tz_convert('America/New_York')
    wall_time = local.dt.tz_localize(None)
    if market_hours == 'all_day_hours':
        # Trading day starts at 20:00 ET, including Sunday evening.
        anchor_wall = (wall_time - pd.Timedelta(hours=20)).dt.normalize() + pd.Timedelta(hours=20)
    elif market_hours == 'regular_hours':
        anchor_wall = wall_time.dt.normalize() + pd.Timedelta(hours=9, minutes=30)
    else:
        raise ValueError('Unsupported SlingShot market hours')
    anchor = anchor_wall.dt.tz_localize('America/New_York')
    for hours in (2, 6):
        period = pd.Timedelta(hours=hours)
        bars[f'htf_{hours}h_bucket'] = anchor + ((local - anchor) // period) * period
    return bars


class SlingShotPaperAgent:
    def __init__(self, state_dir, *, slippage_bps=5., source='robinhood_regular', market_hours='regular_hours'):
        if not np.isfinite(slippage_bps) or slippage_bps < 0:
            raise ValueError('slippage_bps must be finite and nonnegative')
        if market_hours not in MARKET_HOURS:
            raise ValueError('Unsupported SlingShot market hours')
        self.market_hours = market_hours
        self.directory = Path(state_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'paper.sqlite3'
        self.strategy = SlingShotStrategy(SlingShotConfig(bar_minutes=15))
        self.slippage_bps = float(slippage_bps)
        self.settings = dict(mode='PAPER', symbol='SOXL', initial_cash=10000.,
                             slippage_bps=self.slippage_bps, source=source, market_hours=market_hours,
                             strategy=asdict(self.strategy.config), fill_model='next_completed_bar_open')
        root = Path(__file__).resolve().parents[1]
        code = b''.join((root / file).read_bytes() for file in (
            'strategy/slingshot_strategy.py', 'run_slingshot_backtest.py',
            'agent/slingshot_paper_agent.py'))
        self.settings['implementation_sha256'] = hashlib.sha256(code).hexdigest()
        with self._connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS bars (time TEXT PRIMARY KEY, open REAL NOT NULL, '
                       'high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS artifacts (name TEXT PRIMARY KEY, value TEXT NOT NULL)')

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db:
                yield db
        finally:
            db.close()

    def last_bar_time(self):
        with self._connect() as db:
            value = db.execute('SELECT MAX(time) FROM bars').fetchone()[0]
        return pd.Timestamp(value) if value else None

    @staticmethod
    def _get(db, key):
        result = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(result[0]) if result else None

    @staticmethod
    def _set(db, key, value):
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, json.dumps(value, allow_nan=False)))

    def update(self, incoming, *, as_of):
        bars = confirmed_session_bars(incoming, as_of, self.market_hours)
        if bars.empty:
            raise ValueError('No completed selected-session bars returned; paper state unchanged')
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            settings = self._get(db, 'settings')
            if settings is not None and settings != self.settings:
                raise ValueError('Paper settings or implementation changed; use a new state directory')
            last = db.execute('SELECT MAX(time) FROM bars').fetchone()[0]
            # Append only. Never revise a signal/fill after it has been recorded.
            new = bars if last is None else bars.loc[bars.time > pd.Timestamp(last)]
            if new.empty:
                summary = self._get(db, 'summary')
                if summary is None:
                    raise RuntimeError('Paper state has bars but no summary')
                summary = dict(summary, status='NO_NEW_COMPLETED_BAR', checked_at=str(pd.Timestamp(as_of)))
                return summary
            rows = [(r.time.isoformat(), r.open, r.high, r.low, r.close, r.volume)
                    for r in new.itertuples(index=False)]
            db.executemany('INSERT INTO bars VALUES (?,?,?,?,?,?)', rows)
            history = pd.read_sql_query('SELECT * FROM bars ORDER BY time', db)
            history['time'] = pd.to_datetime(history.time, utc=True)
            dates = history.time.dt.tz_convert('America/New_York').dt.date
            same_session = dates == dates.shift()
            gap_count = int((same_session & (history.time.diff() != pd.Timedelta(minutes=15))).sum())
            if self.market_hours == 'regular_hours' and gap_count:
                raise ValueError('Missing intraday bars; wait for complete data before advancing paper state')
            indicators = self.strategy.calculate_indicators(add_session_buckets(history, self.market_hours))
            if not indicators[READY].iloc[-1].notna().all():
                raise ValueError('Insufficient indicator warmup; need more selected-session history')
            start = self._get(db, 'paper_start')
            if start is None:
                # Do not simulate trades from downloaded historical setups on first launch.
                start = pd.Timestamp(as_of).tz_convert('UTC').ceil('15min').isoformat()
                self._set(db, 'paper_start', start)
                self._set(db, 'settings', self.settings)
            window = indicators.loc[indicators.time >= pd.Timestamp(start)].reset_index(drop=True)
            if not window.empty and not window[READY].iloc[0].notna().all():
                raise ValueError('Indicators were not ready at the paper start')
            if window.empty:
                signals = window
                trades = pd.DataFrame()
                equity = pd.DataFrame()
                result = dict(initial_cash=10000., final_equity=10000., return_pct=0.,
                              closed_trades=0, realized_pnl=0., open_position=None,
                              unfilled_final_bar_signals=[])
                signal_state = {}
            else:
                signals = self.strategy._replay(window)
                result, trades, equity = simulate(signals, initial_cash=10000., slippage_bps=self.slippage_bps)
                last_signal = signals.iloc[-1]
                signal_state = json.loads(last_signal[[
                    'signal', 'reason', 'sling_pending', 'sling_target', 'strong_mode',
                    'full_2h_confirmed', 'r3_armed', 'reentry_locked']].to_json())
            summary = dict(mode='PAPER', symbol='SOXL', timeframe='15Min', session=self.market_hours, data_gap_count=gap_count,
                           status='INITIALIZED_FLAT' if window.empty else 'UPDATED',
                           paper_start=start, checked_at=str(pd.Timestamp(as_of)),
                           latest_completed_bar=history.time.iloc[-1].isoformat(),
                           history_bars=len(history), new_bars=len(new), paper_bars=len(window),
                           signal_state=signal_state, **result)
            summary['slippage_bps_per_side'] = self.slippage_bps
            self._set(db, 'summary', summary)
            for name, frame in [('signals', signals), ('trades', trades), ('equity', equity)]:
                db.execute('INSERT OR REPLACE INTO artifacts VALUES (?,?)', (name, frame.to_csv(index=False)))
        self.export()
        return summary

    def export(self):
        """SQLite is authoritative; CSV/JSON files are replaceable view artifacts."""
        with self._connect() as db:
            summary = self._get(db, 'summary')
            files = [(f'{name}.csv', value) for name, value in db.execute('SELECT name,value FROM artifacts')]
        if summary is not None:
            files.append(('summary.json', json.dumps(summary, indent=2, allow_nan=False)))
        for name, value in files:
            target = self.directory / name
            temporary = target.with_suffix(target.suffix + '.tmp')
            temporary.write_text(value)
            temporary.replace(target)
