import argparse
import contextlib
from pathlib import Path

import pandas as pd

from core.config import Config
from core.logger import setup_logger
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from indicators.technical_indicators import add_indicators
from strategy.most_only_strategy import MostOnlyStrategy

logger = setup_logger()


@contextlib.contextmanager
def most_percent_for_symbol(symbol: str, override: float | None = None):
    original = Config.MOST_PERCENT
    Config.MOST_PERCENT = float(override) if override is not None else Config.most_percent_for_symbol(symbol)
    try:
        yield
    finally:
        Config.MOST_PERCENT = original


@contextlib.contextmanager
def entry_ema_filter(enabled: bool):
    original = Config.MOST_ENTRY_EMA_FILTER_ENABLED
    Config.MOST_ENTRY_EMA_FILTER_ENABLED = enabled
    try:
        yield
    finally:
        Config.MOST_ENTRY_EMA_FILTER_ENABLED = original


@contextlib.contextmanager
def carryover_buy(enabled: bool):
    original = Config.MOST_CARRYOVER_BUY_ENABLED
    Config.MOST_CARRYOVER_BUY_ENABLED = enabled
    try:
        yield
    finally:
        Config.MOST_CARRYOVER_BUY_ENABLED = original


@contextlib.contextmanager
def lower_low_filter(enabled: bool):
    original = Config.MOST_LOWER_LOW_FILTER_ENABLED
    Config.MOST_LOWER_LOW_FILTER_ENABLED = enabled
    try:
        yield
    finally:
        Config.MOST_LOWER_LOW_FILTER_ENABLED = original


def minimum_indicator_bars() -> int:
    return max(
        Config.ENTRY_EMA_PERIOD,
        Config.EMA_SLOW,
        Config.ATR_PERIOD + 1,
        Config.ADX_PERIOD * 2,
        Config.VOLUME_MA_PERIOD,
    )


def simulate_trades(df: pd.DataFrame, initial_cash: float) -> tuple[dict, list[dict]]:
    cash = float(initial_cash)
    shares = 0
    entry_price = 0.0
    entry_time = None
    trades = []
    equity_curve = []

    for _, row in df.iterrows():
        price = float(row["close"])
        signal = row.get("signal", "HOLD")
        time_et = row["time_et"]

        if shares <= 0 and signal == "BUY":
            position_value = min(cash, initial_cash) * Config.MOST_POSITION_FRACTION
            shares = int(position_value / price)
            if shares > 0:
                entry_price = price
                entry_time = time_et
                cash -= shares * price
                trades.append(
                    {
                        "side": "BUY",
                        "time": str(time_et),
                        "shares": shares,
                        "price": round(price, 2),
                        "reason": row.get("reason", ""),
                        "setup": row.get("setup", ""),
                    }
                )

        elif shares > 0 and signal == "SELL":
            pnl = (price - entry_price) * shares
            cash += shares * price
            trades.append(
                {
                    "side": "SELL",
                    "time": str(time_et),
                    "shares": shares,
                    "price": round(price, 2),
                    "pnl": round(pnl, 2),
                    "return_pct": round(((price / entry_price) - 1) * 100, 2),
                    "entry_time": str(entry_time),
                    "reason": row.get("reason", ""),
                    "setup": row.get("setup", ""),
                }
            )
            shares = 0
            entry_price = 0.0
            entry_time = None

        equity_curve.append(cash + shares * price)

    open_position = None
    if shares > 0:
        last = df.iloc[-1]
        last_price = float(last["close"])
        open_position = {
            "shares": shares,
            "entry_price": round(entry_price, 2),
            "entry_time": str(entry_time),
            "last_price": round(last_price, 2),
            "unrealized_pnl": round((last_price - entry_price) * shares, 2),
            "unrealized_return_pct": round(((last_price / entry_price) - 1) * 100, 2),
        }

    equity = pd.Series(equity_curve, dtype=float)
    sells = [trade for trade in trades if trade["side"] == "SELL"]
    wins = [trade for trade in sells if trade["pnl"] > 0]
    losses = [trade for trade in sells if trade["pnl"] < 0]
    max_drawdown = 0.0
    if not equity.empty:
        drawdown = equity / equity.cummax() - 1
        max_drawdown = float(drawdown.min() * 100)

    final_equity = float(equity.iloc[-1]) if not equity.empty else cash
    summary = {
        "initial_cash": round(initial_cash, 2),
        "final_equity": round(final_equity, 2),
        "total_return_pct": round(((final_equity / initial_cash) - 1) * 100, 2),
        "max_drawdown_pct": round(max_drawdown, 2),
        "round_trips": len(sells),
        "buy_signals_taken": len([trade for trade in trades if trade["side"] == "BUY"]),
        "win_rate_pct": round((len(wins) / len(sells)) * 100, 2) if sells else 0.0,
        "gross_profit": round(sum(trade["pnl"] for trade in wins), 2),
        "gross_loss": round(sum(trade["pnl"] for trade in losses), 2),
        "realized_pnl": round(sum(trade["pnl"] for trade in sells), 2),
        "open_position": open_position,
    }
    return summary, trades


def write_outputs(symbol: str, window_label: str, signals: pd.DataFrame, trades: list[dict]) -> tuple[Path, Path]:
    output_dir = Path("results")
    output_dir.mkdir(exist_ok=True)
    stamp = pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).strftime("%Y%m%d_%H%M%S")
    base = f"most_only_backtest_{symbol.lower()}_{window_label}_{stamp}"
    signals_path = output_dir / f"{base}_signals.csv"
    trades_path = output_dir / f"{base}_trades.csv"

    signal_columns = [
        "time",
        "time_et",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "most_trail1",
        "most_trail2",
        "ema_entry",
        "signal",
        "setup",
        "reason",
    ]
    signals[[col for col in signal_columns if col in signals.columns]].to_csv(
        signals_path,
        index=False,
    )
    pd.DataFrame(trades).to_csv(trades_path, index=False)
    return signals_path, trades_path


def output_window_label(days: int | None, start: str | None, end: str | None) -> str:
    if start:
        start_label = pd.Timestamp(start).strftime("%Y%m%d")
        if end:
            end_label = pd.Timestamp(end).strftime("%Y%m%d")
            return start_label if start_label == end_label else f"{start_label}_{end_label}"
        return start_label
    return f"{days}d"


def main():
    parser = argparse.ArgumentParser(description="Run a MOST-only broker-data backtest.")
    parser.add_argument("--symbol", default="SOXL")
    parser.add_argument("--days", type=int, default=Config.BACKTEST_DAYS)
    parser.add_argument("--start", help="Start date/time, e.g. 2026-06-12")
    parser.add_argument("--end", help="End date/time, e.g. 2026-06-13")
    parser.add_argument(
        "--session-date",
        help="Score only one market session after indicator/trail warmup, e.g. 2026-06-12",
    )
    parser.add_argument("--timeframe", default=Config.TIMEFRAME)
    parser.add_argument("--initial-cash", type=float, default=Config.MOST_LIVE_CAPITAL_CAP)
    parser.add_argument("--most-percent", type=float, help="Override MOST percent for this run")
    parser.add_argument(
        "--disable-entry-ema-filter",
        action="store_true",
        help="Allow MOST crossover buys even when close is below the entry EMA.",
    )
    parser.add_argument(
        "--disable-carryover-buy",
        action="store_true",
        help="Disable carryover BUY after MOST crossover below entry EMA.",
    )
    parser.add_argument(
        "--disable-lower-low-filter",
        action="store_true",
        help="Allow MOST crossover/carryover buys even when lower-low structure exists.",
    )
    parser.add_argument(
        "--include-all-day-hours",
        action="store_true",
        help="Score all fetched bars instead of filtering to the configured regular session.",
    )
    args = parser.parse_args()

    symbol = args.symbol.upper()
    logger.info(
        f"{Config.BROKER} MOST-only backtest | symbol={symbol} | days={args.days} | "
        f"start={args.start} | end={args.end} | "
        f"timeframe={args.timeframe}"
    )

    fetcher = DataFetcher()
    df = fetcher.fetch_bars(
        symbol,
        days=args.days,
        start=args.start,
        end=args.end,
        timeframe=args.timeframe,
    )
    if df.empty:
        raise RuntimeError(f"{symbol}: no {Config.BROKER} bars returned")

    if args.include_all_day_hours:
        df = df.copy()
        df["time"] = pd.to_datetime(df["time"])
        df["time_et"] = df["time"].dt.tz_convert(Config.MARKET_TIMEZONE)
    else:
        df = filter_regular_trading_hours(df)
    if len(df) < minimum_indicator_bars():
        raise RuntimeError(
            f"{symbol}: only {len(df)} tested bars; "
            f"need at least {minimum_indicator_bars()}"
        )

    df = add_indicators(df)
    if df.empty:
        raise RuntimeError(f"{symbol}: no rows left after indicator preparation")

    strategy = MostOnlyStrategy()
    with (
        most_percent_for_symbol(symbol, args.most_percent),
        entry_ema_filter(not args.disable_entry_ema_filter),
        carryover_buy(not args.disable_carryover_buy),
        lower_low_filter(not args.disable_lower_low_filter),
    ):
        signals = strategy.generate_signals(df)

    scored_signals = signals
    if args.session_date:
        session_date = pd.Timestamp(args.session_date).date()
        scored_signals = signals[signals["time_et"].dt.date == session_date].reset_index(drop=True)
        if scored_signals.empty:
            raise RuntimeError(f"{symbol}: no bars found for session {session_date}")

    summary, trades = simulate_trades(scored_signals, initial_cash=args.initial_cash)
    window_label = output_window_label(args.days, args.start, args.end)
    if args.session_date:
        window_label = pd.Timestamp(args.session_date).strftime("%Y%m%d")
    signals_path, trades_path = write_outputs(symbol, window_label, scored_signals, trades)

    print(f"Symbol: {symbol}")
    if args.start:
        print(f"Window: {args.start} to {args.end or 'now'}")
    else:
        print(f"Days: {args.days}")
    print(f"Timeframe: {args.timeframe}")
    print(
        "Session bars: "
        f"{'all fetched bars' if args.include_all_day_hours else 'regular-session filtered'}"
    )
    most_percent = args.most_percent if args.most_percent is not None else Config.most_percent_for_symbol(symbol)
    print(f"MOST percent: {most_percent:.2f}%")
    print(
        "Entry EMA filter: "
        f"{'disabled' if args.disable_entry_ema_filter else 'enabled'}"
    )
    print(
        "Carryover BUY: "
        f"{'disabled' if args.disable_carryover_buy else 'enabled'}"
    )
    print(
        "Lower-low filter: "
        f"{'disabled' if args.disable_lower_low_filter else 'enabled'}"
    )
    if args.session_date:
        print(f"Session scored: {args.session_date}")
        print(f"Warmup bars fetched: {len(signals)}")
    print(f"Bars tested: {len(scored_signals)}")
    print(f"First bar ET: {scored_signals.iloc[0]['time_et']}")
    print(f"Last bar ET: {scored_signals.iloc[-1]['time_et']}")
    print(f"Initial cash: ${summary['initial_cash']:,.2f}")
    print(f"Final equity: ${summary['final_equity']:,.2f}")
    print(f"Total return: {summary['total_return_pct']:.2f}%")
    print(f"Max drawdown: {summary['max_drawdown_pct']:.2f}%")
    print(f"Round trips: {summary['round_trips']}")
    print(f"Buys taken: {summary['buy_signals_taken']}")
    print(f"Win rate: {summary['win_rate_pct']:.2f}%")
    print(f"Realized PnL: ${summary['realized_pnl']:,.2f}")
    print(f"Gross profit: ${summary['gross_profit']:,.2f}")
    print(f"Gross loss: ${summary['gross_loss']:,.2f}")
    if summary["open_position"]:
        pos = summary["open_position"]
        print(
            "Open position: "
            f"{pos['shares']} shares from ${pos['entry_price']:,.2f}, "
            f"last ${pos['last_price']:,.2f}, "
            f"unrealized ${pos['unrealized_pnl']:,.2f} "
            f"({pos['unrealized_return_pct']:.2f}%)"
        )
    else:
        print("Open position: none")
    print(f"Signals CSV: {signals_path}")
    print(f"Trades CSV: {trades_path}")


if __name__ == "__main__":
    main()
