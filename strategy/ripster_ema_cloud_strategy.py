import pandas as pd


class RipsterEmaCloudStrategy:
    signal_cloud_options = {"EMA Cloud 1", "EMA Cloud 2", "EMA Cloud 3"}
    cloud_lengths = {
        "EMA Cloud 1": (8, 9),
        "EMA Cloud 2": (5, 12),
        "EMA Cloud 3": (34, 50),
        "EMA Cloud 4": (72, 89),
        "EMA Cloud 5": (180, 200),
    }

    def __init__(
        self,
        ma_type: str = "EMA",
        signal_cloud: str = "EMA Cloud 1",
        source: str = "hl2",
        lengths: dict[str, tuple[int, int]] | None = None,
    ):
        self.ma_type = ma_type.upper()
        self.signal_cloud = signal_cloud
        self.source_name = source.lower()
        self.lengths = dict(self.cloud_lengths)
        if lengths:
            self.lengths.update(lengths)
        self._validate()

    def _validate(self):
        if self.ma_type not in {"EMA", "SMA"}:
            raise ValueError(f"Unsupported MA type: {self.ma_type}")
        if self.signal_cloud not in self.signal_cloud_options:
            raise ValueError(f"Unsupported signal cloud: {self.signal_cloud}")
        if self.signal_cloud not in self.lengths:
            raise ValueError(f"Missing signal cloud lengths: {self.signal_cloud}")
        for cloud, values in self.lengths.items():
            if len(values) != 2:
                raise ValueError(f"{cloud} must define short and long lengths")
            short_len, long_len = values
            if short_len < 1 or long_len < 1:
                raise ValueError(f"{cloud} lengths must be positive")

    def source(self, df: pd.DataFrame) -> pd.Series:
        if self.source_name == "open":
            return df["open"]
        if self.source_name == "high":
            return df["high"]
        if self.source_name == "low":
            return df["low"]
        if self.source_name == "close":
            return df["close"]
        if self.source_name == "hlc3":
            return (df["high"] + df["low"] + df["close"]) / 3
        if self.source_name in {"ohlc4", "hlco4"}:
            return (df["open"] + df["high"] + df["low"] + df["close"]) / 4
        return (df["high"] + df["low"]) / 2

    def moving_average(self, src: pd.Series, length: int) -> pd.Series:
        if self.ma_type == "SMA":
            return src.rolling(length).mean()
        return src.ewm(span=length, adjust=False).mean()

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["signal"] = "HOLD"
        df["reason"] = ""
        df["setup"] = ""
        df["hold_reason"] = ""

        src = self.source(df)
        for cloud, (short_len, long_len) in self.lengths.items():
            cloud_id = cloud.lower().replace(" ", "_")
            df[f"{cloud_id}_short_ma"] = self.moving_average(src, short_len)
            df[f"{cloud_id}_long_ma"] = self.moving_average(src, long_len)

        signal_cloud_id = self.signal_cloud.lower().replace(" ", "_")
        short_col = f"{signal_cloud_id}_short_ma"
        long_col = f"{signal_cloud_id}_long_ma"
        df["signal_short_ma"] = df[short_col]
        df["signal_long_ma"] = df[long_col]

        for i in range(1, len(df)):
            row = df.iloc[i]
            prev = df.iloc[i - 1]
            if (
                pd.isna(prev["signal_short_ma"])
                or pd.isna(prev["signal_long_ma"])
                or pd.isna(row["signal_short_ma"])
                or pd.isna(row["signal_long_ma"])
            ):
                continue

            crossed_above = (
                prev["signal_short_ma"] <= prev["signal_long_ma"]
                and row["signal_short_ma"] > row["signal_long_ma"]
            )
            crossed_below = (
                prev["signal_short_ma"] >= prev["signal_long_ma"]
                and row["signal_short_ma"] < row["signal_long_ma"]
            )

            if crossed_above:
                df.at[i, "signal"] = "BUY"
                df.at[i, "setup"] = "RIPSTER_EMA_CLOUD_CROSSOVER"
                df.at[i, "reason"] = (
                    f"{self.signal_cloud} short MA crossed above long MA"
                )
            elif crossed_below:
                df.at[i, "signal"] = "SELL"
                df.at[i, "setup"] = "RIPSTER_EMA_CLOUD_CROSSUNDER"
                df.at[i, "reason"] = (
                    f"{self.signal_cloud} short MA crossed below long MA"
                )

        return df
