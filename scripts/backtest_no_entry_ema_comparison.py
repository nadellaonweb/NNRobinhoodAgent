"""Read-only historical simulation; never instantiates a broker or places orders."""
import json
import argparse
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

OUT = ROOT / 'results/ema_filter_comparison_20260709_20260916'
START = pd.Timestamp('2026-07-09', tz='America/Phoenix').tz_convert('UTC')
END = min(pd.Timestamp('2026-09-17', tz='America/Phoenix').tz_convert('UTC'), pd.Timestamp.now(tz='UTC')).floor('10min')
SYMBOLS = ['SOXL', 'TECL', 'NVDL', 'TSLL', 'TNA']


def summarize(trades):
    values = [t['pnl'] for t in trades]
    wins = [v for v in values if v > 0]
    losses = [v for v in values if v < 0]
    return dict(closed_trades=len(values), wins=len(wins), losses=len(losses),
                win_rate_pct=100 * len(wins) / len(values) if values else 0,
                realized_pnl=sum(values), gross_profit=sum(wins), gross_loss=sum(losses),
                profit_factor=sum(wins) / -sum(losses) if losses else None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--enable-entry-ema-filter', action='store_true')
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    Config.MOST_ENTRY_EMA_FILTER_ENABLED = args.enable_entry_ema_filter
    all_trades, summaries, coverage = [], {}, {}
    for symbol in SYMBOLS:
        cache = OUT / f'{symbol}_bars.json'
        if cache.exists():
            df = pd.read_json(cache, orient='records')
            df['time'] = pd.to_datetime(df['time'], utc=True)
        else:
            df = DataFetcher().fetch_bars(symbol, start=START-pd.Timedelta(days=14), end=END, timeframe='10Min', bounds='24_5')
            if df.empty:
                raise RuntimeError(f'{symbol}: no historical data')
            df.to_json(cache, orient='records', date_format='iso')
        df = df[(df['time'] + pd.Timedelta(minutes=10) <= END)].copy()
        df = add_indicators(filter_regular_trading_hours(df))
        Config.MOST_PERCENT = Config.most_percent_for_symbol(symbol)
        df = MostOnlyStrategy().generate_signals(df)
        warmup = int((df['time'] < START).sum())
        assert warmup >= 50, f'{symbol}: insufficient warmup'
        df = df[df['time'] >= START].reset_index(drop=True)
        assert not df.empty and df['time'].is_unique and df['time'].is_monotonic_increasing
        coverage[symbol] = dict(bars=len(df), warmup_bars=warmup, first=str(df.iloc[0]['time']), last=str(df.iloc[-1]['time']))
        entry = None
        trades = []
        buys = 0
        for row in df.to_dict('records'):
            if entry is None and row['signal'] == 'BUY':
                entry = row
                buys += 1
            elif entry is not None and row['signal'] == 'SELL':
                trades.append(dict(symbol=symbol, entry_time=str(entry['time']), exit_time=str(row['time']),
                                   quantity=1, entry_price=entry['close'], exit_price=row['close'],
                                   pnl=row['close']-entry['close']))
                entry = None
        summaries[symbol] = summarize(trades)
        summaries[symbol]['entries'] = buys
        summaries[symbol]['unrealized_pnl'] = float(df.iloc[-1]['close']-entry['close']) if entry is not None else 0
        summaries[symbol]['open_position'] = dict(entry_time=str(entry['time']), entry_price=entry['close'], quantity=1) if entry is not None else None
        all_trades.extend(trades)
        print(symbol, json.dumps(summaries[symbol]), flush=True)
    actual = json.loads((ROOT/'results/closed_trades_entire_history_20260916.json').read_text())
    actual_summary = summarize([dict(pnl=float(t['realized_gain'])) for t in actual])
    output = dict(assumptions=dict(start=str(START), end_exclusive=str(END), timeframe='10Min',
                  session='24_5', symbols=SYMBOLS, shares_per_entry=1, entry_ema_filter=args.enable_entry_ema_filter,
                  lower_low_filter=Config.MOST_LOWER_LOW_FILTER_ENABLED, carryover=Config.MOST_CARRYOVER_BUY_ENABLED,
                  most_percent=Config.MOST_PERCENT, execution='signal bar close; zero fees/slippage; start flat; no forced end liquidation'),
                  coverage=coverage, symbols=summaries, backtest=summarize(all_trades), actual=actual_summary,
                  trades=all_trades)
    filename = 'ema_enabled_control.json' if args.enable_entry_ema_filter else 'comparison.json'
    (OUT/filename).write_text(json.dumps(output, indent=2)+'\n')
    print('TOTAL', json.dumps(output['backtest']), 'ACTUAL', json.dumps(actual_summary), flush=True)


if __name__ == '__main__':
    main()
