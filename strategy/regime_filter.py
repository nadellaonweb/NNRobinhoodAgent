import pandas as pd

from core.config import Config


class RegimeFilter:
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"

    def detect(self, df: pd.DataFrame) -> str:
        if df.empty:
            return self.NEUTRAL

        daily = self._to_daily(df)
        if len(daily) < Config.REGIME_SLOW_EMA:
            return self.NEUTRAL

        daily["ema_fast"] = daily["close"].ewm(
            span=Config.REGIME_FAST_EMA,
            adjust=False,
        ).mean()
        daily["ema_slow"] = daily["close"].ewm(
            span=Config.REGIME_SLOW_EMA,
            adjust=False,
        ).mean()

        latest = daily.iloc[-1]

        if latest["close"] > latest["ema_fast"] > latest["ema_slow"]:
            return self.BULLISH

        if latest["close"] < latest["ema_fast"] < latest["ema_slow"]:
            return self.BEARISH

        return self.NEUTRAL

    def _to_daily(self, df: pd.DataFrame) -> pd.DataFrame:
        daily = df.copy()
        daily["time"] = pd.to_datetime(daily["time"])

        if "time_et" in daily.columns:
            daily["session"] = daily["time_et"].dt.date
        else:
            daily["session"] = daily["time"].dt.date

        daily = daily.groupby("session", as_index=False).agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )

        return daily.dropna().reset_index(drop=True)
