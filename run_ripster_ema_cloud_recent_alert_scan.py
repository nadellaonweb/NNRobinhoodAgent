import argparse
import copy
import time
from datetime import timedelta

import pandas as pd

import run_ripster_ema_cloud_alerts as alert_runner
from alerts.discord_alerts import DiscordAlerts
from core.config import Config
from core.logger import setup_logger
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from strategy.ripster_ema_cloud_strategy import RipsterEmaCloudStrategy

logger = setup_logger()


def recent_signal_rows(signals: pd.DataFrame, lookback_hours: float) -> pd.DataFrame:
    if signals.empty:
        return signals
    now_utc = pd.Timestamp.now(tz="UTC")
    start_utc = now_utc - timedelta(hours=lookback_hours)
    times = pd.to_datetime(signals["time"], utc=True)
    return signals[
        (times >= start_utc)
        & (times <= now_utc)
        & (signals["signal"].isin(["BUY", "SELL"]))
    ].reset_index(drop=True)


def scan_symbol(
    symbol: str,
    fetcher: DataFetcher,
    strategy: RipsterEmaCloudStrategy,
    alerts: DiscordAlerts,
    state: dict,
    lookback_hours: float,
    alert_delay_seconds: float,
    send_alerts: bool,
) -> list[dict]:
    timeframe = Config.ripster_timeframe_for_symbol(symbol)
    logger.info(
        f"Scanning {symbol} Ripster signals | "
        f"lookback={lookback_hours:g}h | timeframe={timeframe}"
    )
    df = fetcher.fetch_bars(
        symbol,
        days=Config.LIVE_LOOKBACK_DAYS,
        timeframe=timeframe,
        bounds=Config.ripster_data_bounds(),
    )
    if df.empty:
        logger.warning(f"{symbol}: empty Ripster dataframe from fetch, skipping")
        return []

    df = filter_regular_trading_hours(
        df,
        market_hours=Config.RIPSTER_DATA_MARKET_HOURS,
    )
    if df.empty:
        logger.warning(
            f"{symbol}: empty Ripster dataframe after market-hours filter, skipping"
        )
        return []

    min_bars = alert_runner.minimum_bars(Config.RIPSTER_SIGNAL_CLOUD)
    if len(df) < min_bars:
        logger.warning(
            f"{symbol}: only {len(df)} Ripster bars; need at least {min_bars}, skipping"
        )
        return []

    signals = strategy.generate_signals(df)
    signals = alert_runner.confirmed_signals(signals, timeframe)
    events = recent_signal_rows(signals, lookback_hours)
    if events.empty:
        logger.info(f"{symbol}: no Ripster BUY/SELL events in last {lookback_hours:g}h")
        return []

    sent = []
    for _, row in events.iterrows():
        alert_type = alert_runner.process_signal_row(
            symbol,
            row,
            alerts,
            state,
            send_alerts=send_alerts,
            persist_state=send_alerts,
        )
        if alert_type:
            sent.append({
                "symbol": symbol,
                "alert_type": alert_type,
                "signal": row["signal"],
                "price": round(float(row["close"]), 2),
                "time": str(row.get("time_et") or row["time"]),
            })
            if send_alerts and alert_delay_seconds > 0:
                time.sleep(alert_delay_seconds)
    return sent


def main():
    parser = argparse.ArgumentParser(
        description="Scan recent Ripster EMA Cloud signals. Defaults to report-only."
    )
    parser.add_argument("--lookback-hours", type=float, default=6.0)
    parser.add_argument("--alert-delay-seconds", type=float, default=1.0)
    parser.add_argument(
        "--send-alerts",
        action="store_true",
        help="Post matching alerts to Discord and update Ripster alert state.",
    )
    args = parser.parse_args()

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
    loaded_state = alert_runner.load_state()
    state = loaded_state if args.send_alerts else copy.deepcopy(loaded_state)
    symbols = Config.ripster_symbols()
    logger.info(
        f"{Config.BROKER} Ripster recent alert scan | "
        f"mode={'SEND_ALERTS' if args.send_alerts else 'REPORT_ONLY'} | "
        f"lookback={args.lookback_hours:g}h | "
        f"order_mode={Config.RIPSTER_ORDER_MODE} | "
        f"alert_market_hours={Config.RIPSTER_MARKET_HOURS} | "
        f"data_market_hours={Config.RIPSTER_DATA_MARKET_HOURS} | "
        f"symbols={symbols} | "
        f"cloud={Config.RIPSTER_SIGNAL_CLOUD} | "
        f"ma_type={Config.RIPSTER_MA_TYPE} | source={Config.RIPSTER_SOURCE}"
    )

    sent = []
    for symbol in symbols:
        sent.extend(
            scan_symbol(
                symbol,
                fetcher,
                strategy,
                alerts,
                state,
                args.lookback_hours,
                args.alert_delay_seconds,
                args.send_alerts,
            )
        )

    if args.send_alerts:
        print(f"Ripster recent scan complete. Alerts sent: {len(sent)}")
    else:
        print(f"Ripster recent scan complete. Matching alerts found: {len(sent)}")
        print("Report-only mode: no Discord alerts sent and state file not updated.")
    for item in sent:
        print(
            f"{item['symbol']} {item['alert_type']} "
            f"{item['signal']} ${item['price']:.2f} {item['time']}"
        )


if __name__ == "__main__":
    main()
