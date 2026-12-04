import math

import numpy as np
import pandas as pd

from core.config import Config


class MostStrategy:
    def entry_ema(self, df: pd.DataFrame) -> pd.Series:
        if "ema_entry" in df.columns:
            return df["ema_entry"]

        return df["close"].ewm(span=Config.ENTRY_EMA_PERIOD, adjust=False).mean()

    def lower_low_structure_exists(self, df: pd.DataFrame, current_pos: int) -> bool:
        if not Config.MOST_LOWER_LOW_FILTER_ENABLED:
            return False

        left = Config.MOST_LOWER_LOW_SWING_LEFT_BARS
        right = Config.MOST_LOWER_LOW_SWING_RIGHT_BARS
        if current_pos < left + right:
            return False

        time_col = "time_et" if "time_et" in df.columns else "time"
        flags = self._lower_low_structure_flags(df, time_col, left, right)
        return flags[current_pos] if current_pos < len(flags) else False

    def _lower_low_structure_flags(
        self,
        df: pd.DataFrame,
        time_col: str,
        left: int,
        right: int,
    ) -> list[bool]:
        cache_key = (id(df), time_col, left, right, len(df))
        if not hasattr(self, "_lower_low_structure_cache"):
            self._lower_low_structure_cache = {}
        cache = self._lower_low_structure_cache
        if cache_key in cache:
            return cache[cache_key]

        flags = [False] * len(df)
        if df.empty or len(df) < left + right + 1:
            cache[cache_key] = flags
            return flags

        dates = pd.to_datetime(df[time_col]).dt.date
        positions_by_date = pd.DataFrame({
            "pos": range(len(df)),
            "date": dates.to_numpy(),
        })

        for _, day_rows in positions_by_date.groupby("date", sort=False):
            positions = day_rows["pos"].to_numpy()
            if len(positions) < left + right + 1:
                continue

            lows = df["low"].iloc[positions].astype(float).reset_index(drop=True)
            swing_lows = [False] * len(lows)
            for pos in range(left, len(lows) - right):
                low = lows.iloc[pos]
                before = lows.iloc[pos - left:pos]
                after = lows.iloc[pos + 1: pos + right + 1]
                if (low < before).all() and (low <= after).all():
                    swing_lows[pos] = True

            confirmed_lows = []
            for local_pos, global_pos in enumerate(positions):
                confirmed_pos = local_pos - right
                if confirmed_pos >= 0 and swing_lows[confirmed_pos]:
                    confirmed_lows.append(float(lows.iloc[confirmed_pos]))
                if len(confirmed_lows) >= 2 and confirmed_lows[-1] < confirmed_lows[-2]:
                    flags[int(global_pos)] = True

        cache[cache_key] = flags
        return flags

    def source(self, df: pd.DataFrame) -> pd.Series:
        s = Config.MOST_SOURCE.lower()
        if s == "high": return df["high"]
        if s == "low": return df["low"]
        if s == "open": return df["open"]
        if s == "hl2": return (df["high"] + df["low"]) / 2
        if s == "hlc3": return (df["high"] + df["low"] + df["close"]) / 3
        if s == "hlco4": return (df["high"] + df["low"] + df["close"] + df["open"]) / 4
        if s == "hlcc4": return (df["high"] + df["low"] + df["close"] * 2) / 4
        if s == "hlccc5": return (df["high"] + df["low"] + df["close"] * 3) / 5
        return df["close"]

    def moving_average(self, df: pd.DataFrame, src: pd.Series) -> pd.Series:
        ma = Config.MOST_MA_TYPE.upper()
        p = Config.MOST_PERIOD
        vol = df["volume"] if "volume" in df.columns else pd.Series(1.0, index=src.index)

        if ma == "SMA":
            return src.rolling(p).mean()

        if ma == "EMA":
            return src.ewm(span=p, adjust=False).mean()

        if ma == "WMA":
            w = np.arange(1, p + 1, dtype=float)
            return src.rolling(p).apply(lambda v: np.dot(v, w) / w.sum(), raw=True)

        if ma == "DEMA":
            e = src.ewm(span=p, adjust=False).mean()
            return 2 * e - e.ewm(span=p, adjust=False).mean()

        if ma == "TEMA":
            e1 = src.ewm(span=p, adjust=False).mean()
            e2 = e1.ewm(span=p, adjust=False).mean()
            e3 = e2.ewm(span=p, adjust=False).mean()
            return 3 * e1 - 3 * e2 + e3

        if ma == "T3":
            f = 0.4
            c1 = -(f ** 3)
            c2 = 3 * f ** 2 + 3 * f ** 3
            c3 = -6 * f ** 2 - 3 * f - 3 * f ** 3
            c4 = 1 + 3 * f + f ** 3 + 3 * f ** 2
            e1 = src.ewm(span=p, adjust=False).mean()
            e2 = e1.ewm(span=p, adjust=False).mean()
            e3 = e2.ewm(span=p, adjust=False).mean()
            e4 = e3.ewm(span=p, adjust=False).mean()
            e5 = e4.ewm(span=p, adjust=False).mean()
            e6 = e5.ewm(span=p, adjust=False).mean()
            return c1 * e6 + c2 * e5 + c3 * e4 + c4 * e3

        if ma == "VWMA":
            return (src * vol).rolling(p).sum() / vol.rolling(p).sum()

        if ma == "TMA":
            return src.rolling(p).mean().rolling(p).mean()

        if ma == "SSMA":
            a1 = math.exp(-1.414 * 3.14159 / p)
            b1 = 2 * a1 * math.cos(1.414 * 3.14159 / p)
            c2 = b1
            c3 = -(a1 ** 2)
            c1 = 1 - c2 - c3
            vals = src.values.astype(float)
            out = np.zeros(len(vals), dtype=float)
            for i, val in enumerate(vals):
                prev_src = vals[i - 1] if i > 0 and not np.isnan(vals[i - 1]) else 0.0
                prev_1 = out[i - 1] if i > 0 and not np.isnan(out[i - 1]) else 0.0
                prev_2 = out[i - 2] if i > 1 and not np.isnan(out[i - 2]) else 0.0
                out[i] = c1 * (val + prev_src) / 2 + c2 * prev_1 + c3 * prev_2
            return pd.Series(out, index=src.index)

        if ma == "EHMA":
            half = max(1, p // 2)
            sq = max(1, round(math.sqrt(p)))
            e_half = src.ewm(span=half, adjust=False).mean()
            e_full = src.ewm(span=p, adjust=False).mean()
            return (2 * e_half - e_full).ewm(span=sq, adjust=False).mean()

        if ma == "LSMA":
            def linreg(v):
                x = np.arange(len(v), dtype=float)
                return np.polyval(np.polyfit(x, v, 1), x[-1])
            return src.rolling(p).apply(linreg, raw=True)

        if ma == "ALMA":
            offset, sigma = 0.6, 4.0
            m = offset * (p - 1)
            s = p / sigma
            weights = np.exp(-0.5 * ((np.arange(p) - m) / s) ** 2)
            weights /= weights.sum()
            return src.rolling(p).apply(lambda v: np.dot(v, weights), raw=True)

        if ma == "SMMA":
            vals = src.values.astype(float)
            out = np.full(len(vals), np.nan)
            for i in range(p - 1, len(vals)):
                if i == p - 1:
                    out[i] = np.nanmean(vals[i - p + 1: i + 1])
                elif not np.isnan(out[i - 1]):
                    out[i] = (out[i - 1] * (p - 1) + vals[i]) / p
            return pd.Series(out, index=src.index)

        if ma == "HMA":
            half = max(1, p // 2)
            sq = max(1, round(math.sqrt(p)))
            w_h = np.arange(1, half + 1, dtype=float)
            w_p = np.arange(1, p + 1, dtype=float)
            w_s = np.arange(1, sq + 1, dtype=float)
            wma_h = src.rolling(half).apply(lambda v: np.dot(v, w_h) / w_h.sum(), raw=True)
            wma_p = src.rolling(p).apply(lambda v: np.dot(v, w_p) / w_p.sum(), raw=True)
            mid = 2 * wma_h - wma_p
            return mid.rolling(sq).apply(lambda v: np.dot(v, w_s) / w_s.sum(), raw=True)

        if ma == "EVWMA":
            vals = src.values.astype(float)
            vols = vol.values.astype(float)
            out = np.full(len(vals), np.nan)
            for i in range(p, len(vals)):
                tv = np.nansum(vols[i - p + 1: i + 1])
                if tv == 0:
                    out[i] = out[i - 1] if not np.isnan(out[i - 1]) else vals[i]
                elif np.isnan(out[i - 1]):
                    out[i] = vals[i]
                else:
                    out[i] = out[i - 1] * (tv - vols[i]) / tv + vols[i] * vals[i] / tv
            return pd.Series(out, index=src.index)

        if ma == "VAR":
            alpha = 2.0 / (p + 1)
            vals = src.values.astype(float)
            out = np.full(len(vals), np.nan)
            for i in range(9, len(vals)):
                ups = sum(max(vals[j] - vals[j - 1], 0.0) for j in range(max(1, i - 8), i + 1))
                dns = sum(max(vals[j - 1] - vals[j], 0.0) for j in range(max(1, i - 8), i + 1))
                denom = ups + dns
                cmo = abs((ups - dns) / denom) if denom else 0.0
                k = alpha * cmo
                prev = out[i - 1] if not np.isnan(out[i - 1]) else vals[i]
                out[i] = k * vals[i] + (1 - k) * prev
            return pd.Series(out, index=src.index)

        if ma == "KAMA":
            fast, slow = 0.666, 0.0645
            vals = src.values.astype(float)
            out = np.full(len(vals), np.nan)
            for i in range(p, len(vals)):
                noise = sum(abs(vals[j] - vals[j - 1]) for j in range(i - p + 1, i + 1))
                sig = abs(vals[i] - vals[i - p])
                ratio = sig / noise if noise else 0.0
                smooth = (ratio * (fast - slow) + slow) ** 2
                prev = out[i - 1] if not np.isnan(out[i - 1]) else vals[i]
                out[i] = prev + smooth * (vals[i] - prev)
            return pd.Series(out, index=src.index)

        return src.ewm(span=p, adjust=False).mean()

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["signal"] = "HOLD"
        df["reason"] = ""
        df["setup"] = ""
        df["hold_reason"] = ""

        src = self.source(df)
        trail1 = self.moving_average(df, src)
        percent = Config.MOST_PERCENT / 100

        trail2_values = []
        for i in range(len(df)):
            t1 = trail1.iloc[i]
            if pd.isna(t1):
                trail2_values.append(float("nan"))
                continue

            pt2 = trail2_values[-1] if trail2_values and not pd.isna(trail2_values[-1]) else 0.0
            pt1 = trail1.iloc[i - 1] if i > 0 and not pd.isna(trail1.iloc[i - 1]) else t1
            sl = t1 * percent

            # Matches Pine Script trail2 ternary exactly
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

        for i in range(1, len(df)):
            row = df.iloc[i]
            prev = df.iloc[i - 1]

            if pd.isna(row["most_trail1"]) or pd.isna(row["most_trail2"]):
                continue

            most_crossed_bullish = (
                prev["most_trail1"] <= prev["most_trail2"]
                and row["most_trail1"] > row["most_trail2"]
            )
            close_above_entry_ema = row["close"] > row["ema_entry"]
            lower_low_structure = self.lower_low_structure_exists(df, i)
            most_crossed_bearish = (
                prev["most_trail1"] >= prev["most_trail2"]
                and row["most_trail1"] < row["most_trail2"]
            )

            if most_crossed_bullish and lower_low_structure:
                df.at[i, "hold_reason"] = "lower_low_structure"

            if most_crossed_bullish and close_above_entry_ema and not lower_low_structure:
                df.at[i, "signal"] = "BUY"
                df.at[i, "setup"] = "MOST_CROSSOVER"
                df.at[i, "reason"] = "MOST Trail1 crossed above Trail2"

            if most_crossed_bearish:
                df.at[i, "signal"] = "SELL"
                df.at[i, "setup"] = "MOST_CROSSUNDER"
                df.at[i, "reason"] = "MOST Trail1 crossed below Trail2"

        return df
