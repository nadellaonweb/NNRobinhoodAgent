"""Offline 15-minute all-day SlingShot backtest, sharing the paper session rules."""
import argparse
import json
from pathlib import Path

import pandas as pd

from agent.slingshot_paper_agent import READY, add_session_buckets, confirmed_session_bars, session_mask
from run_slingshot_backtest import simulate
from strategy.slingshot_strategy import SlingShotConfig, SlingShotStrategy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--start', default='2026-09-05T00:00:00-07:00')
    parser.add_argument('--end', default='2026-12-04T00:00:00-07:00')
    parser.add_argument('--output', default='results/slingshot_soxl_15m_all_day_90d')
    args = parser.parse_args()
    start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError('Supply ordered timezone-aware start and end timestamps')
    raw = pd.read_csv(args.input)
    history = confirmed_session_bars(raw, end, 'all_day_hours')
    strategy = SlingShotStrategy(SlingShotConfig(bar_minutes=15))
    print(f'Calculating all-day indicators on {len(history)} completed candles...', flush=True)
    indicators = strategy.calculate_indicators(add_session_buckets(history, 'all_day_hours'))
    window = indicators.loc[(indicators.time >= start) & (indicators.time < end)].reset_index(drop=True)
    if window.empty or not window[READY].iloc[0].notna().all():
        raise ValueError('No test data or insufficient indicator warmup')
    signals = strategy._replay(window)
    base = Path(args.output)
    base.parent.mkdir(parents=True, exist_ok=True)
    signals.to_csv(str(base) + '_signals.csv', index=False)
    regular = session_mask(window.time, 'regular_hours')
    manifest = Path(args.input).with_name(Path(args.input).stem + '_manifest.json')
    summary = dict(symbol='SOXL', timeframe='15Min', session='all_day_hours', data_bounds='24_5',
                   start=str(start), end_exclusive=str(end), first_bar=str(window.time.iloc[0]),
                   last_bar=str(window.time.iloc[-1]), last_bar_close=str(window.time.iloc[-1] + pd.Timedelta(minutes=15)),
                   bars=len(window), weekday_0930_1600_bars=int(regular.sum()), outside_weekday_0930_1600_bars=int((~regular).sum()),
                   warmup_bars=int((history.time < start).sum()), warmup_ready=True,
                   data_manifest=json.loads(manifest.read_text()) if manifest.exists() else None,
                   assumptions=['Start flat; preceding 60 calendar days warm indicators only',
                       'Full available cash, integer shares, no leverage, $10,000 starting balance',
                       'Fill queued BUY then SELL at next available bar open; no closing-price lookahead',
                       'No commissions; 0 and 5 basis points per-side slippage scenarios',
                       'Retain source bar counts: 3 bars = 45 minutes; 48 bars = 12 trading hours',
                       '2h/6h buckets anchored at 20:00 America/New_York; Sunday evening through Friday evening',
                       'Only complete 15-minute groups; sparse gaps retained, no fabricated prices',
                       'Mark remaining positions to final close, no forced liquidation',
                       'Python indicator port not numerically verified against TradingView export',
                       'All-day actual spreads and execution costs may exceed fixed slippage assumption'])
    for cost in (0., 5.):
        result, trades, equity = simulate(signals, slippage_bps=cost)
        label = f'{int(cost)}bps'
        summary[label] = result
        trades.to_csv(str(base) + f'_{label}_trades.csv', index=False)
        equity.to_csv(str(base) + f'_{label}_equity.csv', index=False)
    Path(str(base) + '_summary.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    main()
