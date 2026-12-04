import pandas as pd
from ta.volatility import AverageTrueRange
from ta.trend import ADXIndicator

from core.config import Config


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()

    # EMA
    df["ema_fast"] = df["close"].ewm(span=Config.EMA_FAST, adjust=False).mean()
    df["ema_slow"] = df["close"].ewm(span=Config.EMA_SLOW, adjust=False).mean()
    df["ema_entry"] = df["close"].ewm(span=Config.ENTRY_EMA_PERIOD, adjust=False).mean()

    # EMA slope
    df["ema_fast_slope"] = df["ema_fast"].diff()

    # ATR
    df["atr"] = AverageTrueRange(
        high=df["high"],
        low=df["low"],
        close=df["close"],
        window=Config.ATR_PERIOD
    ).average_true_range()

    # ADX
    adx = ADXIndicator(
        high=df["high"],
        low=df["low"],
        close=df["close"],
        window=Config.ADX_PERIOD
    )

    df["adx"] = adx.adx()
    df["adx_pos"] = adx.adx_pos()
    df["adx_neg"] = adx.adx_neg()

    # Volume MA
    df["volume_ma"] = df["volume"].rolling(Config.VOLUME_MA_PERIOD).mean()

    # Intraday VWAP. Reset each session instead of carrying price/volume
    # across the whole backtest window.
    typical_price = (df["high"] + df["low"] + df["close"]) / 3
    session = df["time_et"].dt.date if "time_et" in df.columns else df["time"].dt.date
    cumulative_pv = (typical_price * df["volume"]).groupby(session).cumsum()
    cumulative_volume = df["volume"].groupby(session).cumsum().replace(0, 1)
    df["vwap"] = cumulative_pv / cumulative_volume

    df = df.dropna().reset_index(drop=True)

    return df
