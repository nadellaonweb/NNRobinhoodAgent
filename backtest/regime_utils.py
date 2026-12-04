from core.config import Config
from core.logger import setup_logger
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from strategy.regime_filter import RegimeFilter

logger = setup_logger()


def get_daily_regime_map(fetcher: DataFetcher, days: int | None = None) -> dict:
    lookback = days or Config.BACKTEST_DAYS
    logger.info(f"Fetching {Config.REGIME_FILTER_SYMBOL} regime data")
    regime_df = fetcher.fetch_bars(Config.REGIME_FILTER_SYMBOL, days=lookback)
    regime_df = filter_regular_trading_hours(regime_df)
    if regime_df.empty:
        logger.warning(
            f"No {Config.REGIME_FILTER_SYMBOL} regime data available; using NEUTRAL"
        )
        return {}

    rf = RegimeFilter()
    daily = rf._to_daily(regime_df)
    daily["ema_fast"] = daily["close"].ewm(span=Config.REGIME_FAST_EMA, adjust=False).mean()
    daily["ema_slow"] = daily["close"].ewm(span=Config.REGIME_SLOW_EMA, adjust=False).mean()

    regime_map = {}
    for _, row in daily.iterrows():
        if row["close"] > row["ema_fast"] > row["ema_slow"]:
            regime_map[row["session"]] = RegimeFilter.BULLISH
        elif row["close"] < row["ema_fast"] < row["ema_slow"]:
            regime_map[row["session"]] = RegimeFilter.BEARISH
        else:
            regime_map[row["session"]] = RegimeFilter.NEUTRAL

    return regime_map
