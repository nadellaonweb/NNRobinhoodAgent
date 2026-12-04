import pandas as pd
from core.config import Config


def filter_regular_trading_hours(
    df: pd.DataFrame,
    market_hours: str | None = None,
) -> pd.DataFrame:
    df = df.copy()
    if df.empty:
        if "time_et" not in df.columns:
            df["time_et"] = pd.Series(dtype="datetime64[ns, UTC]")
        return df.reset_index(drop=True)

    # Broker market data arrives in UTC. Convert to the configured market timezone.
    df["time"] = pd.to_datetime(df["time"])
    df["time_et"] = df["time"].dt.tz_convert(Config.MARKET_TIMEZONE)

    def in_configured_session(ts) -> bool:
        if not Config.session_allows_day(ts, market_hours):
            return False
        market_data_start = pd.to_datetime(
            Config.session_data_start_for_day(ts, market_hours)
        ).time()
        market_data_end = pd.to_datetime(
            Config.session_data_end_for_day(ts, market_hours)
        ).time()
        return market_data_start <= ts.time() <= market_data_end

    df = df[df["time_et"].apply(in_configured_session)]

    return df.reset_index(drop=True)
