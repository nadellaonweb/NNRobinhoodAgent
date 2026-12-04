import ctypes
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import run_ripster_ema_cloud_alerts
from alerts.discord_alerts import DiscordAlerts
from core.config import Config, current_date_patterns
from core.logger import setup_logger

logger = setup_logger()
alerts = DiscordAlerts(
    env_var="RIPSTER_DISCORD_WEBHOOK_URL",
    label="Ripster EMA Cloud",
)
ET = ZoneInfo(Config.MARKET_TIMEZONE)
POLL_SECONDS = 300
SOURCE_MISSING_WARNING_SECONDS = 30 * 60
SOURCE_MISSING_STOP_SECONDS = 60 * 60
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
PID_PATH = Path(__file__).resolve().parent / "results" / "ripster_ema_cloud_alerts.pid.json"


def market_time():
    return datetime.now(ET)


def parse_market_time(value: str):
    return datetime.strptime(value, "%H:%M").time()


def execution_start_for(now):
    start = parse_market_time(
        Config.session_data_start_for_day(now, Config.RIPSTER_MARKET_HOURS)
    )
    return now.replace(
        hour=start.hour,
        minute=start.minute,
        second=0,
        microsecond=0,
    )


def execution_stop_for(now):
    stop = parse_market_time(
        Config.session_order_stop_for_day(now, Config.RIPSTER_MARKET_HOURS)
    )
    return now.replace(
        hour=stop.hour,
        minute=stop.minute,
        second=0,
        microsecond=0,
    )


def loop_stop_for(now):
    stop = parse_market_time(
        Config.session_loop_stop_for_day(now, Config.RIPSTER_MARKET_HOURS)
    )
    return now.replace(
        hour=stop.hour,
        minute=stop.minute,
        second=0,
        microsecond=0,
    )


def within_execution_window(now):
    if not Config.session_allows_day(now, Config.RIPSTER_MARKET_HOURS):
        return False
    return execution_start_for(now) <= now < execution_stop_for(now)


def past_loop_stop(now):
    if not Config.session_allows_day(now, Config.RIPSTER_MARKET_HOURS):
        return True
    return now >= loop_stop_for(now)


def wait_until_next_poll():
    now = time.time()
    time.sleep(max(5, POLL_SECONDS - (now % POLL_SECONDS)))


def ripster_source_date_key(now: datetime) -> str:
    return current_date_patterns(
        Config.MARKET_TIMEZONE,
        Config.RIPSTER_TICKER_SOURCE_DAY_START,
        now=now,
    )[0]


def source_wait_elapsed_seconds(now: datetime) -> int:
    elapsed = now - execution_start_for(now)
    return max(0, int(elapsed.total_seconds()))


def source_missing_detail(
    now: datetime,
    source_date: str,
    elapsed_seconds: int,
) -> str:
    return (
        f"source_date={source_date} | "
        f"timestamp={now.strftime('%Y-%m-%d %H:%M:%S %Z')} | "
        f"elapsed_minutes={elapsed_seconds // 60} | "
        f"source_dir={Config.RIPSTER_TICKER_HTML_DIR}"
    )


def ensure_ripster_source_ready(
    now: datetime,
    source_gate_state: dict,
) -> bool:
    source_date = ripster_source_date_key(now)
    if source_gate_state.get("processed_source_date") == source_date:
        return True
    if source_gate_state.get("abandoned_source_date") == source_date:
        return False

    symbols = Config.ripster_source_symbols(now=now)
    if symbols:
        source_gate_state["processed_source_date"] = source_date
        logger.info(
            "Current Ripster ticker source processed | "
            f"source_date={source_date} | symbols={symbols}"
        )
        return True

    source_files = Config.ripster_source_files(now=now)
    elapsed_seconds = source_wait_elapsed_seconds(now)
    detail = source_missing_detail(now, source_date, elapsed_seconds)

    if (
        not source_files
        and elapsed_seconds >= SOURCE_MISSING_WARNING_SECONDS
        and source_gate_state.get("warning_source_date") != source_date
    ):
        logger.warning(f"RIPSTER_SOURCE_FILE_MISSING_30M | {detail}")
        alerts.agent_status("RIPSTER_SOURCE_FILE_MISSING_30M", detail)
        source_gate_state["warning_source_date"] = source_date

    if not source_files and elapsed_seconds >= SOURCE_MISSING_STOP_SECONDS:
        if source_gate_state.get("final_source_date") != source_date:
            logger.error(f"RIPSTER_SOURCE_FILE_NOT_FOUND_FINAL | {detail}")
            alerts.agent_status("RIPSTER_SOURCE_FILE_NOT_FOUND_FINAL", detail)
            source_gate_state["final_source_date"] = source_date
        source_gate_state["abandoned_source_date"] = source_date
        return False

    found_detail = (
        f"source_files={[path.name for path in source_files]}"
        if source_files
        else "source_files=[]"
    )
    logger.info(
        "Waiting for current Ripster ticker source | "
        f"{detail} | {found_detail} | next_check_in={POLL_SECONDS}s"
    )
    return False


def keep_system_awake():
    if hasattr(ctypes, "windll"):
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        )


def allow_system_sleep():
    if hasattr(ctypes, "windll"):
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)


def write_pid_file():
    PID_PATH.parent.mkdir(parents=True, exist_ok=True)
    PID_PATH.write_text(json.dumps({
        "pid": os.getpid(),
        "started_at": datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S ET"),
        "script": Path(__file__).name,
        "source": "ripster_alert_loop",
    }, indent=2))


def clear_pid_file():
    try:
        data = json.loads(PID_PATH.read_text()) if PID_PATH.exists() else {}
        if int(data.get("pid", 0) or 0) == os.getpid():
            PID_PATH.unlink(missing_ok=True)
    except Exception:
        pass


def startup_status_detail() -> str:
    return (
        "Ripster EMA Cloud Alert Agent | "
        f"Enabled={Config.RIPSTER_ALERTS_ENABLED} | "
        f"OrderMode={Config.RIPSTER_ORDER_MODE} | "
        f"Symbols={Config.ripster_symbols()} | "
        f"Timeframe={Config.RIPSTER_TIMEFRAME} | "
        f"AlertMarketHours={Config.RIPSTER_MARKET_HOURS} | "
        f"DataMarketHours={Config.RIPSTER_DATA_MARKET_HOURS} | "
        f"SignalCloud={Config.RIPSTER_SIGNAL_CLOUD} | "
        f"MA={Config.RIPSTER_MA_TYPE} | "
        f"Source={Config.RIPSTER_SOURCE} | "
        f"ConfirmOnClose={Config.RIPSTER_CONFIRM_ON_CLOSE}"
    )


def main():
    logger.info("Ripster EMA Cloud alert live loop started")
    Config.validate_ripster_alert_security()
    started_at = market_time()
    logger.info(
        f"Mode={Config.MODE} | Broker={Config.BROKER} | "
        f"AlertMarketHours={Config.RIPSTER_MARKET_HOURS} | "
        f"DataMarketHours={Config.RIPSTER_DATA_MARKET_HOURS} | "
        f"ExecutionWindow={Config.session_data_start_for_day(started_at, Config.RIPSTER_MARKET_HOURS)}-"
        f"{Config.session_order_stop_for_day(started_at, Config.RIPSTER_MARKET_HOURS)} ET | "
        f"LoopStop={Config.session_loop_stop_for_day(started_at, Config.RIPSTER_MARKET_HOURS)} ET | "
        f"Poll={POLL_SECONDS}s"
    )
    alerts.agent_status("STARTED", startup_status_detail())
    write_pid_file()
    keep_system_awake()

    try:
        if Config.MODE != "ROBINHOOD_AGENTIC":
            logger.warning("Ripster alert loop stopped: Config.MODE is not live mode")
            alerts.agent_status("STOPPED", "Config.MODE is not ROBINHOOD_AGENTIC")
            return

        source_gate_state = {}
        while True:
            now = market_time()

            if not Config.session_allows_day(now, Config.RIPSTER_MARKET_HOURS):
                logger.info(
                    "Ripster alert loop stopped | "
                    f"outside configured days | {now.strftime('%Y-%m-%d %H:%M:%S %Z')}"
                )
                alerts.agent_status("STOPPED", "Outside configured trading days")
                break

            if past_loop_stop(now):
                logger.info(
                    f"Ripster alert loop stopped | {now.strftime('%H:%M:%S %Z')}"
                )
                alerts.agent_status(
                    "STOPPED",
                    f"After configured window | {now.strftime('%H:%M:%S %Z')}",
                )
                break

            if within_execution_window(now):
                if not ensure_ripster_source_ready(now, source_gate_state):
                    if (
                        source_gate_state.get("abandoned_source_date")
                        == ripster_source_date_key(now)
                    ):
                        time.sleep(60)
                        continue
                    wait_until_next_poll()
                    continue

                logger.info(
                    f"Ripster alert tick | {now.strftime('%Y-%m-%d %H:%M:%S %Z')}"
                )
                try:
                    run_ripster_ema_cloud_alerts.main()
                except Exception as exc:
                    logger.error(
                        f"Ripster alert tick failed: {type(exc).__name__}: {exc}"
                    )
                    alerts.agent_status(
                        "ERROR",
                        f"Ripster alert tick failed: {type(exc).__name__}: {exc}",
                    )
                wait_until_next_poll()
            else:
                logger.info(
                    f"Outside Ripster execution window | {now.strftime('%H:%M:%S %Z')}"
                )
                time.sleep(60)
    finally:
        clear_pid_file()
        allow_system_sleep()


if __name__ == "__main__":
    main()
