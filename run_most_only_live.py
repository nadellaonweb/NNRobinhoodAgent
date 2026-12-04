import contextlib
import sqlite3
from pathlib import Path

import pandas as pd

from agent.most_only_agent import MostOnlyAgent
from backtest.regime_utils import get_daily_regime_map
from core.config import Config
from core.logger import setup_logger
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from indicators.technical_indicators import add_indicators
from strategy.most_only_strategy import MostOnlyStrategy
from strategy.regime_filter import RegimeFilter

logger = setup_logger()
BAR_CHECKPOINT_PATH = Path(__file__).resolve().parent / "results" / "most_only_processed_bars.sqlite3"


def completed_bars(df: pd.DataFrame, timeframe: str, as_of: pd.Timestamp) -> pd.DataFrame:
    """Keep only bars whose opening timestamp plus duration has elapsed."""
    durations = {"3Min": 3, "5Min": 5, "10Min": 10, "15Min": 15}
    if timeframe not in durations:
        raise ValueError(f"Unsupported MOST bar-close timeframe: {timeframe}")
    cutoff = pd.Timestamp(as_of)
    if cutoff.tzinfo is None:
        raise ValueError("Bar-close cutoff must be timezone-aware")
    result = df.copy()
    result["time"] = pd.to_datetime(result["time"], utc=True)
    closes = result["time"] + pd.Timedelta(minutes=durations[timeframe])
    return (
        result.loc[closes <= cutoff.tz_convert("UTC")]
        .sort_values("time")
        .drop_duplicates("time", keep="last")
        .reset_index(drop=True)
    )


def claim_completed_bar(symbol: str, timeframe: str, bar_time, path: Path) -> bool:
    """Persist an at-most-once processing attempt, including across restarts.

    Claim before broker/alert side effects. If processing fails, this candle is
    not retried automatically; the next completed candle can still be processed.
    SQLite makes competing claims atomic, and errors fail closed.
    """
    timestamp = pd.Timestamp(bar_time)
    if timestamp.tzinfo is None:
        raise ValueError("Bar timestamp must be timezone-aware")
    stamp = timestamp.tz_convert("UTC").isoformat(timespec="microseconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS processed_bars ("
            "symbol TEXT NOT NULL, timeframe TEXT NOT NULL, bar_time TEXT NOT NULL, "
            "PRIMARY KEY (symbol, timeframe))"
        )
        cursor = db.execute(
            "INSERT INTO processed_bars (symbol, timeframe, bar_time) VALUES (?, ?, ?) "
            "ON CONFLICT(symbol, timeframe) DO UPDATE SET bar_time = excluded.bar_time "
            "WHERE excluded.bar_time > processed_bars.bar_time",
            (symbol, timeframe, stamp),
        )
        return cursor.rowcount == 1


@contextlib.contextmanager
def most_percent_for_symbol(symbol: str):
    original = Config.MOST_PERCENT
    Config.MOST_PERCENT = Config.most_percent_for_symbol(symbol)
    try:
        yield
    finally:
        Config.MOST_PERCENT = original


def minimum_indicator_bars() -> int:
    return max(
        Config.ENTRY_EMA_PERIOD,
        Config.EMA_SLOW,
        Config.ATR_PERIOD + 1,
        Config.ADX_PERIOD * 2,
        Config.VOLUME_MA_PERIOD,
    )


def log_most_only_diagnostics(symbol: str, latest: pd.Series):
    relation = "above" if latest["most_trail1"] > latest["most_trail2"] else "below"
    detail_parts = []

    ema_entry = latest.get("ema_entry")
    if ema_entry is not None and not pd.isna(ema_entry):
        ema_relation = "above" if latest["close"] > ema_entry else "below"
        detail_parts.append(
            f"ema_entry={ema_entry:.2f} | close_vs_ema={ema_relation}"
        )

    hold_reason = latest.get("hold_reason")
    if hold_reason:
        detail_parts.append(f"hold_reason={hold_reason}")

    detail_text = f" | {' | '.join(detail_parts)}" if detail_parts else ""
    logger.info(
        f"{symbol}: MOST-only state | trail1={latest['most_trail1']:.2f} "
        f"{relation} trail2={latest['most_trail2']:.2f} | "
        f"signal={latest['signal']} | close={latest['close']:.2f}"
        f"{detail_text}"
    )


def main(*, as_of: pd.Timestamp | None = None):
    Config.validate_security()

    fetcher = DataFetcher()
    agent = MostOnlyAgent()
    strategy = MostOnlyStrategy()

    regime_map = get_daily_regime_map(fetcher, days=Config.REGIME_LOOKBACK_DAYS)
    today = pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).date()
    today_regime = regime_map.get(today, RegimeFilter.NEUTRAL)
    logger.info(f"Today's regime: {today_regime}")
    timeframes = {
        symbol: Config.timeframe_for_symbol(symbol)
        for symbol in Config.most_symbols()
    }
    logger.info(
        f"{Config.BROKER} MOST-only live run | timeframes={timeframes} | "
        f"symbols={Config.most_symbols()} | SignalTiming=bar_close | "
        f"EntryEMAFilter={Config.MOST_ENTRY_EMA_FILTER_ENABLED} | "
        f"LowerLowFilter={Config.MOST_LOWER_LOW_FILTER_ENABLED}"
    )

    for symbol in Config.most_symbols():
        timeframe = Config.timeframe_for_symbol(symbol)
        # Capture before the request: data fetched during a boundary crossing
        # must not be mistaken for a finalized candle from before that crossing.
        cutoff = pd.Timestamp.now(tz="UTC") if as_of is None else as_of
        logger.info(f"Fetching {symbol} data | timeframe={timeframe}")
        df = fetcher.fetch_bars(
            symbol,
            days=Config.LIVE_LOOKBACK_DAYS,
            timeframe=timeframe,
        )
        if df is None or df.empty:
            logger.warning(f"{symbol}: empty dataframe from fetch, skipping")
            continue

        df = completed_bars(df, timeframe, cutoff)
        if df.empty:
            logger.info(f"{symbol}: no completed {timeframe} candles yet, skipping")
            continue
        df = filter_regular_trading_hours(df)
        if df.empty:
            logger.warning(f"{symbol}: empty dataframe after market-hours filter, skipping")
            continue
        min_bars = minimum_indicator_bars()
        if len(df) < min_bars:
            logger.warning(
                f"{symbol}: only {len(df)} regular-session bars; "
                f"need at least {min_bars} for indicators, skipping"
            )
            continue

        try:
            df = add_indicators(df)
        except (IndexError, ValueError) as exc:
            logger.warning(
                f"{symbol}: indicator calculation skipped: {type(exc).__name__}: {exc}"
            )
            continue
        if df.empty:
            logger.warning(f"{symbol}: empty dataframe after indicators, skipping")
            continue

        with most_percent_for_symbol(symbol):
            df = strategy.generate_signals(df)

        if df is None or df.empty:
            logger.warning(f"{symbol}: empty dataframe after signal generation, skipping")
            continue

        latest = df.iloc[-1]
        if not claim_completed_bar(symbol, timeframe, latest["time"], BAR_CHECKPOINT_PATH):
            logger.info(
                f"{symbol}: completed candle already processed | "
                f"timeframe={timeframe} | bar_open={latest['time']}"
            )
            continue
        logger.info(
            f"{symbol}: processing completed candle | "
            f"timeframe={timeframe} | bar_open={latest['time']} | timing=bar_close"
        )
        log_most_only_diagnostics(symbol, latest)
        agent.process_symbol(symbol, latest, today_regime)


if __name__ == "__main__":
    main()
