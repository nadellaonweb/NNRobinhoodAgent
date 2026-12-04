"""SOXL-only 15-minute paper runner: historical-data access, simulated fills only."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import pandas as pd

from agent.slingshot_paper_agent import SlingShotPaperAgent, exclusive_session, MARKET_HOURS

ROOT = Path(__file__).resolve().parent


class HistoricalDataOnlyClient:
    """Narrow the MCP client capability before attaching it to the data fetcher."""
    def __init__(self, client, bounds='regular'):
        if bounds not in MARKET_HOURS.values():
            raise ValueError('Unsupported paper data bounds')
        self._client = client
        self.bounds = bounds

    def call_tool(self, name, arguments=None):
        if name != 'get_equity_historicals':
            raise PermissionError('Paper runner permits historical market data only')
        if not arguments or arguments.get('symbols') != ['SOXL'] or arguments.get('bounds') != self.bounds:
            raise PermissionError('Paper runner is restricted to SOXL data in the selected session')
        return self._client.call_tool(name, arguments)


def fetch_paper_bars(start, end, market_hours='regular_hours'):
    # Lazy imports keep the offline mode entirely separate from credentials/network.
    from data.data_fetcher import DataFetcher
    fetcher = DataFetcher()
    bounds = MARKET_HOURS[market_hours]
    fetcher.client = HistoricalDataOnlyClient(fetcher.client, bounds=bounds)
    raw = fetcher.fetch_bars('SOXL', start=start.isoformat(), end=end.isoformat(),
                             timeframe='5Min', bounds=bounds)
    if raw.empty:
        return raw
    raw = raw.loc[raw.time + pd.Timedelta(minutes=5) <= end].copy()
    if raw.time.duplicated().any():
        raise ValueError('Duplicate source candles')
    grouped = raw.set_index('time').resample('15min', label='left', closed='left')
    bars = grouped.agg(dict(open='first', high='max', low='min', close='last', volume='sum'))
    # A partially delivered 15-minute candle must never be frozen into the ledger.
    return bars.loc[grouped.size() == 3].reset_index()


def main():
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--loop', action='store_true', help='Poll read-only market data until Ctrl-C')
    parser.add_argument('--input', type=Path, help='Offline SOXL selected-session OHLCV CSV; one update only')
    parser.add_argument('--as-of', help='Timezone-aware replay cutoff; allowed only with --input')
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--market-hours', choices=sorted(MARKET_HOURS),
                        default=os.getenv('SLINGSHOT_MARKET_HOURS', 'all_day_hours'))
    parser.add_argument('--slippage-bps', type=float, default=5.)
    parser.add_argument('--poll-seconds', type=int, default=60)
    args = parser.parse_args()
    if args.input and args.loop:
        parser.error('--input cannot be combined with --loop')
    if args.as_of and not args.input:
        parser.error('--as-of is for offline replay only')
    if args.poll_seconds < 15:
        parser.error('--poll-seconds must be at least 15')
    if args.input and not args.state_dir:
        parser.error('Offline replay requires its own explicit --state-dir')
    if args.market_hours not in MARKET_HOURS:
        parser.error('SLINGSHOT_MARKET_HOURS must be regular_hours or all_day_hours')
    directory = args.state_dir or ROOT / 'results' / f'slingshot_paper_{args.market_hours}'
    with exclusive_session(directory):
        agent = SlingShotPaperAgent(directory, slippage_bps=args.slippage_bps,
                                   source='offline_csv' if args.input else f'robinhood_{MARKET_HOURS[args.market_hours]}',
                                   market_hours=args.market_hours)
        notifier = None
        if not args.input:
            from alerts.slingshot_paper_alerts import SlingShotPaperAlerts
            notifier = SlingShotPaperAlerts.from_environment(directory)
        while True:
            try:
                cutoff = pd.Timestamp(args.as_of) if args.as_of else pd.Timestamp.now(tz='UTC')
                if args.input:
                    bars = pd.read_csv(args.input)
                else:
                    last = agent.last_bar_time()
                    start = last - pd.Timedelta(days=1) if last is not None else cutoff - pd.Timedelta(days=60)
                    bars = fetch_paper_bars(start, cutoff, args.market_hours)
                summary = agent.update(bars, as_of=cutoff)
                print(json.dumps(summary, indent=2), flush=True)
                if notifier is not None:
                    try:
                        print('PAPER Discord:', notifier.dispatch(), flush=True)
                    except Exception as exc:
                        print(f'PAPER Discord delivery deferred: {type(exc).__name__}', file=sys.stderr, flush=True)
            except Exception as exc:
                if not args.loop:
                    raise
                print(f'PAPER update failed; retrying in {args.poll_seconds}s: {type(exc).__name__}: {exc}',
                      file=sys.stderr, flush=True)
            if not args.loop:
                break
            time.sleep(args.poll_seconds)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('SlingShot paper runner stopped; saved state retained.')
