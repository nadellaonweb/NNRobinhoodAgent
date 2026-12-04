import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from alerts.discord_alerts import DiscordAlerts
from core.config import Config
from core.logger import setup_logger

logger = setup_logger()
alerts = DiscordAlerts(
    env_var="RIPSTER_DISCORD_WEBHOOK_URL",
    label="Ripster EMA Cloud",
)
ET = ZoneInfo(Config.MARKET_TIMEZONE)
ROOT = Path(__file__).resolve().parent
AGENT_SCRIPT = ROOT / "live_loop_ripster_ema_cloud_alerts.py"
SUPERVISOR_PID_PATH = ROOT / "results" / "ripster_ema_cloud_supervisor.pid.json"
RESTART_DELAY_SECONDS = 60
IDLE_SLEEP_SECONDS = 60


def market_time() -> datetime:
    return datetime.now(ET)


def parse_market_time(value: str):
    return datetime.strptime(value, "%H:%M").time()


def is_window_day(now: datetime) -> bool:
    return Config.session_allows_day(now, Config.RIPSTER_MARKET_HOURS)


def loop_start_for(now: datetime) -> datetime:
    start = parse_market_time(
        Config.session_data_start_for_day(now, Config.RIPSTER_MARKET_HOURS)
    )
    return now.replace(
        hour=start.hour,
        minute=start.minute,
        second=0,
        microsecond=0,
    )


def loop_stop_for(now: datetime) -> datetime:
    stop = parse_market_time(
        Config.session_loop_stop_for_day(now, Config.RIPSTER_MARKET_HOURS)
    )
    return now.replace(
        hour=stop.hour,
        minute=stop.minute,
        second=0,
        microsecond=0,
    )


def in_loop_window(now: datetime) -> bool:
    if not is_window_day(now):
        return False
    return loop_start_for(now) <= now < loop_stop_for(now)


def next_loop_start(now: datetime) -> datetime:
    candidate = now
    for _ in range(10):
        start = loop_start_for(candidate)
        stop = loop_stop_for(candidate)
        if is_window_day(candidate) and now < stop:
            return start if now <= start else now
        candidate = (candidate + timedelta(days=1)).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
    return loop_start_for(candidate)


def fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S %Z")


def send_status(status: str, detail: str):
    logger.info(f"{status} | {detail}")
    alerts.agent_status(status, detail)


def process_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire_supervisor_lock() -> bool:
    if SUPERVISOR_PID_PATH.exists():
        try:
            state = json.loads(SUPERVISOR_PID_PATH.read_text())
            existing_pid = int(state.get("pid", 0) or 0)
        except Exception:
            existing_pid = 0

        if process_exists(existing_pid):
            detail = (
                f"existing_pid={existing_pid} | "
                f"attempted_start={fmt(market_time())} | "
                "reason=duplicate_ripster_supervisor_blocked"
            )
            logger.warning(f"SUPERVISOR_ALREADY_RUNNING | {detail}")
            alerts.agent_status("SUPERVISOR_ALREADY_RUNNING", detail)
            return False

    SUPERVISOR_PID_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUPERVISOR_PID_PATH.write_text(json.dumps({
        "pid": os.getpid(),
        "started_at": fmt(market_time()),
        "script": Path(__file__).name,
    }, indent=2))
    return True


def release_supervisor_lock():
    try:
        if not SUPERVISOR_PID_PATH.exists():
            return
        state = json.loads(SUPERVISOR_PID_PATH.read_text())
        if int(state.get("pid", 0) or 0) == os.getpid():
            SUPERVISOR_PID_PATH.unlink()
    except Exception as exc:
        logger.warning(f"Failed to release Ripster supervisor lock: {exc}")


def wait_until_loop_window():
    while True:
        now = market_time()
        if in_loop_window(now):
            return

        next_start = next_loop_start(now)
        logger.info(
            "Ripster supervisor waiting | "
            f"now={fmt(now)} | next_start={fmt(next_start)} | "
            f"execution_window={Config.session_data_start_for_day(now, Config.RIPSTER_MARKET_HOURS)}-"
            f"{Config.session_order_stop_for_day(now, Config.RIPSTER_MARKET_HOURS)} ET | "
            f"loop_stop={Config.session_loop_stop_for_day(now, Config.RIPSTER_MARKET_HOURS)} ET | "
            f"alert_market_hours={Config.RIPSTER_MARKET_HOURS} | "
            f"data_market_hours={Config.RIPSTER_DATA_MARKET_HOURS}"
        )
        time.sleep(IDLE_SLEEP_SECONDS)


def launch_agent() -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(AGENT_SCRIPT)],
        cwd=str(ROOT),
    )


def main():
    Config.validate_ripster_alert_security()
    if not acquire_supervisor_lock():
        return

    supervisor_started = market_time()
    send_status(
        "RIPSTER_SUPERVISOR_STARTED",
        (
            f"supervisor_started={fmt(supervisor_started)} | "
            f"configured_start={Config.session_data_start_for_day(supervisor_started, Config.RIPSTER_MARKET_HOURS)} ET | "
            f"configured_stop={Config.session_loop_stop_for_day(supervisor_started, Config.RIPSTER_MARKET_HOURS)} ET | "
            f"order_mode={Config.RIPSTER_ORDER_MODE} | "
            f"alert_market_hours={Config.RIPSTER_MARKET_HOURS} | "
            f"data_market_hours={Config.RIPSTER_DATA_MARKET_HOURS} | "
            f"symbols={Config.ripster_symbols()} | "
            f"timeframe={Config.RIPSTER_TIMEFRAME} | "
            f"cloud={Config.RIPSTER_SIGNAL_CLOUD} | "
            f"restart_delay={RESTART_DELAY_SECONDS}s"
        ),
    )

    try:
        restart_count = 0
        while True:
            wait_until_loop_window()
            start_time = market_time()
            stop_time = loop_stop_for(start_time)
            send_status(
                "RIPSTER_PROCESS_STARTED",
                (
                    f"started_at={fmt(start_time)} | "
                    f"scheduled_stop={fmt(stop_time)} | "
                    f"restart_count={restart_count}"
                ),
            )

            process = launch_agent()
            exit_code = process.wait()
            stopped_at = market_time()
            still_in_window = in_loop_window(stopped_at)

            if exit_code == 0 and not still_in_window:
                send_status(
                    "RIPSTER_PROCESS_STOPPED",
                    (
                        f"stopped_at={fmt(stopped_at)} | "
                        f"scheduled_stop={fmt(loop_stop_for(stopped_at))} | "
                        "reason=normal_after_window_stop | "
                        f"next_start={fmt(next_loop_start(stopped_at))}"
                    ),
                )
                restart_count = 0
                continue

            restart_count += 1
            reason = "crash_or_error_exit" if exit_code != 0 else "unexpected_window_exit"
            send_status(
                "RIPSTER_PROCESS_RESTARTING",
                (
                    f"stopped_at={fmt(stopped_at)} | "
                    f"exit_code={exit_code} | "
                    f"reason={reason} | "
                    f"restart_at={fmt(stopped_at + timedelta(seconds=RESTART_DELAY_SECONDS))} | "
                    f"restart_count={restart_count}"
                ),
            )
            time.sleep(RESTART_DELAY_SECONDS)
    finally:
        release_supervisor_lock()


if __name__ == "__main__":
    main()
