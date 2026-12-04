import pandas as pd

from core.config import Config
from strategy.most_strategy import MostStrategy


class MostOnlyStrategy(MostStrategy):
    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["signal"] = "HOLD"
        df["reason"] = ""
        df["setup"] = ""
        df["hold_reason"] = ""

        src = self.source(df)
        trail1 = self.moving_average(df, src)
        percent = self._percent()

        trail2_values = []
        for i in range(len(df)):
            t1 = trail1.iloc[i]
            if pd.isna(t1):
                trail2_values.append(float("nan"))
                continue

            pt2 = trail2_values[-1] if trail2_values and not pd.isna(trail2_values[-1]) else 0.0
            pt1 = trail1.iloc[i - 1] if i > 0 and not pd.isna(trail1.iloc[i - 1]) else t1
            sl = t1 * percent

            if t1 > pt2 and pt1 > pt2:
                t2 = max(pt2, t1 - sl)
            elif t1 < pt2 and pt1 < pt2:
                t2 = min(pt2, t1 + sl)
            elif t1 > pt2:
                t2 = t1 - sl
            else:
                t2 = t1 + sl

            trail2_values.append(t2)

        df["most_trail1"] = trail1
        df["most_trail2"] = pd.Series(trail2_values, index=df.index)
        df["ema_entry"] = self.entry_ema(df)

        carryover_buy_pending = False
        for i in range(1, len(df)):
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            if pd.isna(row["most_trail1"]) or pd.isna(row["most_trail2"]):
                continue

            most_crossed_bullish = (
                prev["most_trail1"] <= prev["most_trail2"]
                and row["most_trail1"] > row["most_trail2"]
            )
            most_is_bullish = row["most_trail1"] > row["most_trail2"]
            most_crossed_bearish = (
                prev["most_trail1"] >= prev["most_trail2"]
                and row["most_trail1"] < row["most_trail2"]
            )
            close_above_entry_ema = row["close"] > row["ema_entry"]
            lower_low_structure = self.lower_low_structure_exists(df, i)

            if (
                Config.MOST_CARRYOVER_BUY_ENABLED
                and
                carryover_buy_pending
                and most_is_bullish
                and close_above_entry_ema
                and not lower_low_structure
            ):
                df.at[i, "signal"] = "BUY"
                df.at[i, "setup"] = "MOST_ONLY_CARRYOVER"
                df.at[i, "reason"] = (
                    "MOST carryover BUY: close crossed above entry EMA while Trail1 above Trail2"
                )
                carryover_buy_pending = False

            if most_crossed_bullish:
                if lower_low_structure:
                    df.at[i, "hold_reason"] = "lower_low_structure"

                entry_ema_ok = (
                    not Config.MOST_ENTRY_EMA_FILTER_ENABLED
                    or close_above_entry_ema
                )
                if not lower_low_structure and entry_ema_ok:
                    df.at[i, "signal"] = "BUY"
                    df.at[i, "setup"] = "MOST_ONLY_CROSSOVER"
                    df.at[i, "reason"] = "MOST Trail1 crossed above Trail2"
                    carryover_buy_pending = False
                elif (
                    Config.MOST_CARRYOVER_BUY_ENABLED
                    and
                    Config.MOST_ENTRY_EMA_FILTER_ENABLED
                    and not lower_low_structure
                    and not close_above_entry_ema
                ):
                    carryover_buy_pending = True

            if most_crossed_bearish:
                df.at[i, "signal"] = "SELL"
                df.at[i, "setup"] = "MOST_ONLY_CROSSUNDER"
                df.at[i, "reason"] = "MOST Trail1 crossed below Trail2"
                carryover_buy_pending = False

        return df

    def _percent(self) -> float:
        from core.config import Config

        return Config.MOST_PERCENT / 100
