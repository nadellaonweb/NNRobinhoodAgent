import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from alerts.discord_alerts import DiscordAlerts
from core.config import Config
from core.logger import setup_logger
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from strategy.ripster_ema_cloud_strategy import RipsterEmaCloudStrategy

logger = setup_logger()
STATE_PATH = Path("results/ripster_ema_cloud_alert_state.json")


def minimum_bars(signal_cloud: str) -> int:
    return max(RipsterEmaCloudStrategy.cloud_lengths[signal_cloud])


def timeframe_duration(timeframe: str) -> timedelta:
    durations = {
        "1Day": timedelta(days=1),
        "3Min": timedelta(minutes=3),
        "5Min": timedelta(minutes=5),
        "10Min": timedelta(minutes=10),
        "15Min": timedelta(minutes=15),
    }
    if timeframe not in durations:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    return durations[timeframe]


def confirmed_signals(signals: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    if not Config.RIPSTER_CONFIRM_ON_CLOSE or signals.empty:
        return signals

    now_utc = pd.Timestamp.now(tz="UTC")
    bar_duration = timeframe_duration(timeframe)
    closed_mask = pd.to_datetime(signals["time"], utc=True) + bar_duration <= now_utc
    return signals[closed_mask].reset_index(drop=True)


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {"sent": [], "long_positions": {}, "short_positions": {}}
    try:
        state = json.loads(STATE_PATH.read_text())
        sent = state.get("sent", [])
        long_positions = state.get("long_positions", {})
        short_positions = state.get("short_positions", {})
        return {
            "sent": sent if isinstance(sent, list) else [],
            "long_positions": long_positions if isinstance(long_positions, dict) else {},
            "short_positions": (
                short_positions if isinstance(short_positions, dict) else {}
            ),
        }
    except Exception as exc:
        logger.warning(f"Failed to load Ripster alert state: {exc}")
        return {"sent": [], "long_positions": {}, "short_positions": {}}


def save_state(state: dict):
    try:
        STATE_PATH.parent.mkdir(exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=2))
    except Exception as exc:
        logger.warning(f"Failed to save Ripster alert state: {exc}")


def signal_key(symbol: str, latest: pd.Series, alert_type: str) -> str:
    signal_time = pd.Timestamp(latest["time"]).isoformat()
    return "|".join([
        symbol.upper(),
        Config.RIPSTER_SIGNAL_CLOUD,
        alert_type.upper(),
        signal_time,
    ])


def already_sent(state: dict, key: str) -> bool:
    return key in state.get("sent", [])


def mark_sent(state: dict, key: str, persist: bool = True):
    sent = state.setdefault("sent", [])
    if key not in sent:
        sent.append(key)
    state["sent"] = sent[-500:]
    if persist:
        save_state(state)


def cloud_3_columns() -> tuple[str, str]:
    return "ema_cloud_3_short_ma", "ema_cloud_3_long_ma"


def above_ema_cloud_3(latest: pd.Series) -> bool:
    short_col, long_col = cloud_3_columns()
    if pd.isna(latest.get(short_col)) or pd.isna(latest.get(long_col)):
        return False
    cloud_top = max(float(latest[short_col]), float(latest[long_col]))
    return float(latest["close"]) > cloud_top


def below_ema_cloud_3(latest: pd.Series) -> bool:
    short_col, long_col = cloud_3_columns()
    if pd.isna(latest.get(short_col)) or pd.isna(latest.get(long_col)):
        return False
    cloud_bottom = min(float(latest[short_col]), float(latest[long_col]))
    return float(latest["close"]) < cloud_bottom


def long_positions(state: dict) -> dict:
    positions = state.setdefault("long_positions", {})
    if not isinstance(positions, dict):
        positions = {}
        state["long_positions"] = positions
    return positions


def has_open_long_position(state: dict, symbol: str) -> bool:
    return symbol.upper() in long_positions(state)


def mark_long_position_open(
    state: dict,
    symbol: str,
    latest: pd.Series,
    persist: bool = True,
):
    long_positions(state)[symbol.upper()] = {
        "entry_price": round(float(latest["close"]), 2),
        "entry_time": str(latest.get("time_et") or latest["time"]),
        "cloud": Config.RIPSTER_SIGNAL_CLOUD,
    }
    if persist:
        save_state(state)


def mark_long_position_closed(state: dict, symbol: str, persist: bool = True):
    positions = long_positions(state)
    positions.pop(symbol.upper(), None)
    if persist:
        save_state(state)


def short_positions(state: dict) -> dict:
    positions = state.setdefault("short_positions", {})
    if not isinstance(positions, dict):
        positions = {}
        state["short_positions"] = positions
    return positions


def has_open_short_position(state: dict, symbol: str) -> bool:
    return symbol.upper() in short_positions(state)


def mark_short_position_open(
    state: dict,
    symbol: str,
    latest: pd.Series,
    persist: bool = True,
):
    short_positions(state)[symbol.upper()] = {
        "entry_price": round(float(latest["close"]), 2),
        "entry_time": str(latest.get("time_et") or latest["time"]),
        "cloud": Config.RIPSTER_SIGNAL_CLOUD,
    }
    if persist:
        save_state(state)


def mark_short_position_closed(state: dict, symbol: str, persist: bool = True):
    positions = short_positions(state)
    positions.pop(symbol.upper(), None)
    if persist:
        save_state(state)


def log_ripster_diagnostics(symbol: str, latest: pd.Series):
    logger.info(
        f"{symbol}: Ripster EMA Cloud state | "
        f"cloud={Config.RIPSTER_SIGNAL_CLOUD} | "
        f"signal={latest['signal']} | close={latest['close']:.2f} | "
        f"short_ma={latest['signal_short_ma']:.2f} | "
        f"long_ma={latest['signal_long_ma']:.2f}"
    )


def process_signal_row(
    symbol: str,
    latest: pd.Series,
    alerts: DiscordAlerts,
    state: dict,
    send_alerts: bool = True,
    persist_state: bool = True,
) -> str | None:
    action = "sent" if send_alerts else "matched"
    log_ripster_diagnostics(symbol, latest)
    signal = str(latest["signal"]).upper()
    if signal == "BUY":
        if has_open_short_position(state, symbol):
            key = signal_key(symbol, latest, "SHORT_CLOSE")
            if already_sent(state, key):
                logger.info(f"{symbol}: Ripster short close alert already sent")
                return None

            if send_alerts:
                delivered = alerts.ripster_short_position_alert(
                    symbol=symbol,
                    side="BUY",
                    price=float(latest["close"]),
                    time=latest.get("time_et") or latest["time"],
                    condition="EMA Cloud 2 BUY",
                )
                if delivered is False:
                    logger.warning(f"{symbol}: Ripster short close alert delivery failed")
                    return None
            mark_short_position_closed(state, symbol, persist=persist_state)
            mark_sent(state, key, persist=persist_state)
            logger.info(f"{symbol}: Ripster short close alert {action}")
            return "SHORT_CLOSE"

        if not above_ema_cloud_3(latest):
            logger.info(f"{symbol}: Ripster BUY ignored | close not above EMA Cloud 3")
            return None
        if has_open_long_position(state, symbol):
            logger.info(f"{symbol}: Ripster BUY ignored | long position already open")
            return None

        key = signal_key(symbol, latest, "LONG_OPEN")
        if already_sent(state, key):
            logger.info(f"{symbol}: Ripster long open alert already sent")
            return None

        if send_alerts:
            delivered = alerts.ripster_long_position_alert(
                symbol=symbol,
                side="BUY",
                price=float(latest["close"]),
                time=latest.get("time_et") or latest["time"],
                condition="MA Cloud 2 BUY above EMA Cloud 3",
            )
            if delivered is False:
                logger.warning(f"{symbol}: Ripster long open alert delivery failed")
                return None
        mark_long_position_open(state, symbol, latest, persist=persist_state)
        mark_sent(state, key, persist=persist_state)
        logger.info(f"{symbol}: Ripster long open alert {action}")
        return "LONG_OPEN"

    if signal == "SELL":
        if not has_open_long_position(state, symbol):
            if not below_ema_cloud_3(latest):
                logger.info(
                    f"{symbol}: Ripster SELL ignored | close not below EMA Cloud 3"
                )
                return None
            if has_open_short_position(state, symbol):
                logger.info(
                    f"{symbol}: Ripster SELL ignored | short position already open"
                )
                return None

            key = signal_key(symbol, latest, "SHORT_OPEN")
            if already_sent(state, key):
                logger.info(f"{symbol}: Ripster short open alert already sent")
                return None

            if send_alerts:
                delivered = alerts.ripster_short_position_alert(
                    symbol=symbol,
                    side="SELL",
                    price=float(latest["close"]),
                    time=latest.get("time_et") or latest["time"],
                    condition="MA Cloud 2 SELL below EMA Cloud 3",
                )
                if delivered is False:
                    logger.warning(f"{symbol}: Ripster short open alert delivery failed")
                    return None
            mark_short_position_open(state, symbol, latest, persist=persist_state)
            mark_sent(state, key, persist=persist_state)
            logger.info(f"{symbol}: Ripster short open alert {action}")
            return "SHORT_OPEN"

        key = signal_key(symbol, latest, "LONG_CLOSE")
        if already_sent(state, key):
            logger.info(f"{symbol}: Ripster long close alert already sent")
            return None

        if send_alerts:
            delivered = alerts.ripster_long_position_alert(
                symbol=symbol,
                side="SELL",
                price=float(latest["close"]),
                time=latest.get("time_et") or latest["time"],
                condition="EMA Cloud 2 SELL",
            )
            if delivered is False:
                logger.warning(f"{symbol}: Ripster long close alert delivery failed")
                return None
        mark_long_position_closed(state, symbol, persist=persist_state)
        mark_sent(state, key, persist=persist_state)
        logger.info(f"{symbol}: Ripster long close alert {action}")
        return "LONG_CLOSE"

    return None


def process_symbol(
    symbol: str,
    fetcher: DataFetcher,
    strategy: RipsterEmaCloudStrategy,
    alerts: DiscordAlerts,
    state: dict,
):
    timeframe = Config.ripster_timeframe_for_symbol(symbol)
    logger.info(f"Fetching {symbol} Ripster data | timeframe={timeframe}")
    df = fetcher.fetch_bars(
        symbol,
        days=Config.LIVE_LOOKBACK_DAYS,
        timeframe=timeframe,
        bounds=Config.ripster_data_bounds(),
    )
    if df.empty:
        logger.warning(f"{symbol}: empty Ripster dataframe from fetch, skipping")
        return

    df = filter_regular_trading_hours(
        df,
        market_hours=Config.RIPSTER_DATA_MARKET_HOURS,
    )
    if df.empty:
        logger.warning(
            f"{symbol}: empty Ripster dataframe after market-hours filter, skipping"
        )
        return

    min_bars = minimum_bars(Config.RIPSTER_SIGNAL_CLOUD)
    if len(df) < min_bars:
        logger.warning(
            f"{symbol}: only {len(df)} Ripster bars; need at least {min_bars}, skipping"
        )
        return

    signals = strategy.generate_signals(df)
    if signals.empty:
        logger.warning(f"{symbol}: empty Ripster signals, skipping")
        return

    signals = confirmed_signals(signals, timeframe)
    if signals.empty:
        logger.info(f"{symbol}: no confirmed Ripster bars yet, skipping")
        return

    latest = signals.iloc[-1]
    process_signal_row(symbol, latest, alerts, state)


def main():
    Config.validate_ripster_alert_security()
    if not Config.RIPSTER_ALERTS_ENABLED:
        logger.info("Ripster EMA Cloud alerts disabled")
        return

    strategy = RipsterEmaCloudStrategy(
        ma_type=Config.RIPSTER_MA_TYPE,
        signal_cloud=Config.RIPSTER_SIGNAL_CLOUD,
        source=Config.RIPSTER_SOURCE,
    )
    fetcher = DataFetcher()
    alerts = DiscordAlerts(
        env_var="RIPSTER_DISCORD_WEBHOOK_URL",
        label="Ripster EMA Cloud",
    )
    state = load_state()
    logger.info(
        f"{Config.BROKER} Ripster EMA Cloud alert run | "
        f"order_mode={Config.RIPSTER_ORDER_MODE} | "
        f"alert_market_hours={Config.RIPSTER_MARKET_HOURS} | "
        f"data_market_hours={Config.RIPSTER_DATA_MARKET_HOURS} | "
        f"symbols={Config.ripster_symbols()} | "
        f"cloud={Config.RIPSTER_SIGNAL_CLOUD} | "
        f"ma_type={Config.RIPSTER_MA_TYPE} | source={Config.RIPSTER_SOURCE}"
    )

    for symbol in Config.ripster_symbols():
        process_symbol(symbol, fetcher, strategy, alerts, state)


if __name__ == "__main__":
    main()
