"""Historical EMA-only comparison. No broker, orders, alerts, or live state writes."""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.config import Config
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from indicators.technical_indicators import add_indicators
from strategy.most_only_strategy import MostOnlyStrategy
from loguru import logger

logger.remove()
logger.add(sys.stdout, level="INFO")
OUT = ROOT / 'results/ema_only_20261026_20261124'
START = pd.Timestamp('2026-10-26', tz='America/Phoenix').tz_convert('UTC')
END = pd.Timestamp('2026-11-24T20:25:00Z')


def stats(trades):
    values = [t['pnl'] for t in trades]
    wins = [v for v in values if v > 1e-9]
    losses = [v for v in values if v < -1e-9]
    equity = peak = drawdown = 0
    for t in sorted(trades, key=lambda t: (t['exit_time'], t['symbol'])):
        equity += t['pnl']
        peak = max(peak, equity)
        drawdown = max(drawdown, peak-equity)
    return dict(closes=len(values), wins=len(wins), losses=len(losses),
                breakeven=len(values)-len(wins)-len(losses),
                win_rate=100*len(wins)/len(values) if values else None,
                pnl=sum(values), gross_profit=sum(wins), gross_loss=sum(losses),
                profit_factor=sum(wins)/-sum(losses) if losses else None,
                realized_drawdown=drawdown)


def simulate(df, symbol, bps):
    position = None
    trades = []
    rows = df.to_dict('records')
    for signal, execution in zip(rows, rows[1:]):
        if signal['time'] < START or execution['time'] >= END:
            continue
        assert execution['time'] >= signal['time'] + pd.Timedelta(minutes=5)
        raw = float(execution['open'])
        if position and (signal['signal'] == 'SELL' or signal['most_trail1'] < signal['most_trail2']):
            price = raw*(1-bps/10000)
            trades.append(dict(symbol=symbol, entry_time=position['time'],
                               exit_time=str(execution['time']), entry_price=position['price'],
                               exit_price=price, quantity=1, pnl=price-position['price']))
            position = None
        elif position is None and signal['signal'] == 'BUY':
            if Config.MOST_ENTRY_EMA_FILTER_ENABLED:
                assert signal['close'] > signal['ema_entry']
            position = dict(time=str(execution['time']), price=raw*(1+bps/10000))
    unrealized = float(rows[-1]['close'])-position['price'] if position else 0
    return trades, dict(position=position, unrealized_pnl=unrealized)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--download', action='store_true')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    symbols = Config.most_symbols()
    assert all(Config.timeframe_for_symbol(s) == '5Min' for s in symbols)
    assert all(Config.order_size_for_symbol(s) == 1 for s in symbols)
    Config.MOST_LOWER_LOW_FILTER_ENABLED = False
    Config.MOST_CARRYOVER_BUY_ENABLED = False
    data = {}
    coverage = {}
    for s in symbols:
        path = OUT / f'{s}_bars.json'
        if not path.exists():
            if not args.download:
                raise RuntimeError('Use --download to retrieve missing historical bars')
            df = DataFetcher().fetch_bars(s, start=START-pd.Timedelta(days=14), end=END, timeframe='5Min')
            assert not df.empty, s
            df.to_json(path, orient='records', date_format='iso')
        df = pd.read_json(path)
        df['time'] = pd.to_datetime(df['time'], utc=True)
        df = df.sort_values('time').drop_duplicates('time')
        df = df[df.time+pd.Timedelta(minutes=5) <= END]
        df = add_indicators(filter_regular_trading_hours(df))
        warmup = int((df.time < START).sum())
        assert warmup >= 100, (s, warmup)
        window = df[df.time >= START]
        assert not window.empty and window.time.is_unique
        assert window.time.iloc[0] < START+pd.Timedelta(days=1)
        assert window.time.iloc[-1] >= END-pd.Timedelta(minutes=15)
        coverage[s] = dict(warmup=warmup, bars=len(window), first=str(window.time.iloc[0]), last=str(window.time.iloc[-1]))
        data[s] = df
    result = dict(assumptions=dict(start=str(START), end=str(END), timeframe='5Min',
        session=Config.ROBINHOOD_MARKET_HOURS, shares=1, ema_period=Config.ENTRY_EMA_PERIOD,
        most_percent={s:Config.most_percent_for_symbol(s) for s in symbols},
        lower_low=False, carryover=False, execution='Next available bar open after completed signal; adverse bps per side; fees excluded',
        initialization='Start flat; 14 calendar days continuous indicator warmup; no forced liquidation; not a replay of live rolling four-day data requests'), coverage=coverage, variants={})
    base_percent = Config.MOST_PERCENT
    for enabled in (False, True):
        Config.MOST_ENTRY_EMA_FILTER_ENABLED = enabled
        name = 'ema_on' if enabled else 'ema_off'
        signals = {}
        for s, df in data.items():
            Config.MOST_PERCENT = base_percent
            Config.MOST_PERCENT = Config.most_percent_for_symbol(s)
            signals[s] = MostOnlyStrategy().generate_signals(df)
        result['variants'][name] = {}
        for bps in (0, 5, 10):
            trades = []
            by_symbol = {}
            for s, df in signals.items():
                closed, position = simulate(df, s, bps)
                trades.extend(closed)
                by_symbol[s] = dict(stats(closed), **position)
            split = pd.Timestamp('2026-11-10', tz='America/Phoenix').tz_convert('UTC')
            halves = {label:stats([t for t in trades if (pd.Timestamp(t['exit_time']) < split) == first])
                      for label, first in [('oct26_nov09', True), ('nov10_nov24', False)]}
            summary = dict(stats(trades), unrealized_pnl=sum(v['unrealized_pnl'] for v in by_symbol.values()))
            result['variants'][name][str(bps)] = dict(summary=summary, symbols=by_symbol, subperiods=halves, trades=trades)
            print(name, bps, json.dumps(summary), flush=True)
    (OUT/'comparison.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
