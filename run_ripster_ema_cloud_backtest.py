import argparse
from pathlib import Path

import pandas as pd

from core.config import Config
from core.logger import setup_logger
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from strategy.ripster_ema_cloud_strategy import RipsterEmaCloudStrategy

logger = setup_logger()


def add_market_time(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["time"] = pd.to_datetime(df["time"])
    df["time_et"] = df["time"].dt.tz_convert(Config.MARKET_TIMEZONE)
    return df


def minimum_bars(signal_cloud: str) -> int:
    return max(RipsterEmaCloudStrategy.cloud_lengths[signal_cloud])


def output_window_label(days: int | None, start: str | None, end: str | None) -> str:
    if start:
        start_label = pd.Timestamp(start).strftime("%Y%m%d")
        if end:
            end_label = pd.Timestamp(end).strftime("%Y%m%d")
            return start_label if start_label == end_label else f"{start_label}_{end_label}"
        return start_label
    return f"{days}d"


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
            position_value = min(cash, initial_cash) * Config.RIPSTER_BACKTEST_POSITION_FRACTION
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


def write_outputs(
    symbol: str,
    window_label: str,
    signals: pd.DataFrame,
    trades: list[dict],
) -> tuple[Path, Path]:
    output_dir = Path("results")
    output_dir.mkdir(exist_ok=True)
    stamp = pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).strftime("%Y%m%d_%H%M%S")
    base = f"ripster_ema_cloud_backtest_{symbol.lower()}_{window_label}_{stamp}"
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
        "signal_short_ma",
        "signal_long_ma",
        "ema_cloud_1_short_ma",
        "ema_cloud_1_long_ma",
        "ema_cloud_2_short_ma",
        "ema_cloud_2_long_ma",
        "ema_cloud_3_short_ma",
        "ema_cloud_3_long_ma",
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


def main():
    parser = argparse.ArgumentParser(
        description="Run a Ripster EMA Cloud crossover broker-data backtest."
    )
    parser.add_argument("--symbol", default="SOXL")
    parser.add_argument("--days", type=int, default=Config.BACKTEST_DAYS)
    parser.add_argument("--start", help="Start date/time, e.g. 2026-07-05")
    parser.add_argument("--end", help="End date/time, e.g. 2026-08-04")
    parser.add_argument("--timeframe", default=Config.RIPSTER_TIMEFRAME)
    parser.add_argument(
        "--initial-cash",
        type=float,
        default=Config.RIPSTER_BACKTEST_INITIAL_CASH,
    )
    parser.add_argument("--ma-type", choices=["EMA", "SMA"], default="EMA")
    parser.add_argument(
        "--source",
        default="hl2",
        choices=["open", "high", "low", "close", "hl2", "hlc3", "ohlc4", "hlco4"],
    )
    parser.add_argument(
        "--signal-cloud",
        choices=["EMA Cloud 1", "EMA Cloud 2", "EMA Cloud 3"],
        default=Config.RIPSTER_SIGNAL_CLOUD,
    )
    parser.add_argument(
        "--include-all-day-hours",
        action="store_true",
        help="Score all fetched bars instead of filtering to the configured regular session.",
    )
    args = parser.parse_args()

    symbol = args.symbol.upper()
    logger.info(
        f"{Config.BROKER} Ripster EMA Cloud backtest | symbol={symbol} | "
        f"days={args.days} | start={args.start} | end={args.end} | "
        f"timeframe={args.timeframe} | signal_cloud={args.signal_cloud}"
    )

    fetcher = DataFetcher()
    bounds = "24_5" if args.include_all_day_hours else Config.ripster_data_bounds()
    df = fetcher.fetch_bars(
        symbol,
        days=args.days,
        start=args.start,
        end=args.end,
        timeframe=args.timeframe,
        bounds=bounds,
    )
    if df.empty:
        raise RuntimeError(f"{symbol}: no {Config.BROKER} bars returned")

    if args.include_all_day_hours:
        df = add_market_time(df)
    else:
        df = filter_regular_trading_hours(
            df,
            market_hours=Config.RIPSTER_DATA_MARKET_HOURS,
        )

    required_bars = minimum_bars(args.signal_cloud)
    if len(df) < required_bars:
        raise RuntimeError(
            f"{symbol}: only {len(df)} tested bars; need at least {required_bars}"
        )

    strategy = RipsterEmaCloudStrategy(
        ma_type=args.ma_type,
        signal_cloud=args.signal_cloud,
        source=args.source,
    )
    signals = strategy.generate_signals(df)
    summary, trades = simulate_trades(signals, initial_cash=args.initial_cash)

    window_label = output_window_label(args.days, args.start, args.end)
    if args.include_all_day_hours:
        window_label = f"{window_label}_all_day"
    signals_path, trades_path = write_outputs(symbol, window_label, signals, trades)

    print(f"Symbol: {symbol}")
    if args.start:
        print(f"Window: {args.start} to {args.end or 'now'}")
    else:
        print(f"Days: {args.days}")
    print(f"Timeframe: {args.timeframe}")
    print(
        "Session bars: "
        f"{'all fetched bars' if args.include_all_day_hours else Config.RIPSTER_DATA_MARKET_HOURS}"
    )
    print(f"MA type: {args.ma_type}")
    print(f"Source: {args.source}")
    print(f"Signal cloud: {args.signal_cloud}")
    print(f"Bars tested: {len(signals)}")
    print(f"First bar ET: {signals.iloc[0]['time_et']}")
    print(f"Last bar ET: {signals.iloc[-1]['time_et']}")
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
