import ctypes
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import run_most_only_live
from agent.most_only_agent import MostOnlyAgent
from alerts.discord_alerts import DiscordAlerts
from core.config import Config
from core.logger import setup_logger

logger = setup_logger()
alerts = DiscordAlerts()
ET = ZoneInfo(Config.MARKET_TIMEZONE)
POLL_SECONDS = 300
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
PID_PATH = Path(__file__).resolve().parent / "results" / "most_only_agent.pid.json"


def market_time():
    return datetime.now(ET)


def within_window(now):
    if not Config.session_allows_day(now):
        return False
    return trading_start_for(now) <= now < trading_stop_for(now)


def within_execution_window(now):
    if not Config.session_allows_day(now):
        return False
    return execution_start_for(now) <= now < execution_stop_for(now)


def past_loop_stop(now):
    if not Config.session_allows_day(now):
        return True
    return now >= trading_stop_for(now)


def wait_until_next_poll():
    now = time.time()
    time.sleep(max(5, POLL_SECONDS - (now % POLL_SECONDS)))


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
        "source": "command_prompt",
    }, indent=2))


def clear_pid_file():
    try:
        data = json.loads(PID_PATH.read_text()) if PID_PATH.exists() else {}
        if int(data.get("pid", 0) or 0) == os.getpid():
            PID_PATH.unlink(missing_ok=True)
    except Exception:
        pass


def create_report_agent():
    return MostOnlyAgent()


def should_send_weekly_report(now):
    return now.weekday() == 4


def should_skip_weekend(now):
    return now.weekday() >= 5 and not Config.session_allows_day(now)


def trading_start_for(now):
    start = datetime.strptime(Config.session_start_for_day(now), "%H:%M").time()
    return now.replace(
        hour=start.hour,
        minute=start.minute,
        second=0,
        microsecond=0,
    )


def execution_start_for(now):
    start = datetime.strptime(Config.session_data_start_for_day(now), "%H:%M").time()
    return now.replace(
        hour=start.hour,
        minute=start.minute,
        second=0,
        microsecond=0,
    )


def execution_stop_for(now):
    stop = datetime.strptime(Config.session_order_stop_for_day(now), "%H:%M").time()
    return now.replace(
        hour=stop.hour,
        minute=stop.minute,
        second=0,
        microsecond=0,
    )


def trading_stop_for(now):
    stop = datetime.strptime(Config.session_loop_stop_for_day(now), "%H:%M").time()
    return now.replace(
        hour=stop.hour,
        minute=stop.minute,
        second=0,
        microsecond=0,
    )


def startup_timeframes() -> dict:
    return {
        symbol: Config.timeframe_for_symbol(symbol)
        for symbol in Config.MOST_SYMBOLS
    }


def startup_open_positions() -> list[str]:
    state_path = Path(MostOnlyAgent.state_path)
    if not state_path.exists():
        return []

    try:
        state = json.loads(state_path.read_text())
    except Exception as exc:
        logger.warning(f"Failed to read startup open positions: {exc}")
        return []

    positions = state.get("positions") or {}
    position_lines = []
    for symbol, position in sorted(positions.items()):
        qty = int(position.get("initial_qty", 0) or 0)
        entry = float(position.get("entry_price", 0) or 0)
        position_lines.append(f"{symbol} qty={qty} entry={entry:.2f}")
    return position_lines


def startup_status_detail() -> str:
    return (
        "Robinhood MOST-only Agent | "
        f"OrderMode={Config.ROBINHOOD_ORDER_MODE} | "
        f"Symbols={Config.MOST_SYMBOLS} | "
        f"Timeframes={startup_timeframes()} | "
        f"OpenPositions={startup_open_positions()}"
    )


def main():
    logger.info("MOST-only live loop started")
    Config.validate_security()
    started_at = market_time()
    logger.info(
        f"Mode={Config.MODE} | Broker={Config.BROKER} | Timeframe={Config.TIMEFRAME} | "
        f"MarketHours={Config.ROBINHOOD_MARKET_HOURS} | "
        f"ProcessWindow={Config.session_start_for_day(started_at)}-"
        f"{Config.session_loop_stop_for_day(started_at)} ET | "
        f"ExecutionWindow={Config.session_data_start_for_day(started_at)}-"
        f"{Config.session_order_stop_for_day(started_at)} ET | "
        f"DataWindow={Config.session_data_start_for_day(started_at)}-"
        f"{Config.session_data_end_for_day(started_at)} ET | "
        f"Poll={POLL_SECONDS}s | Overnight=True"
    )
    alerts.agent_status(
        "STARTED",
        startup_status_detail(),
    )
    write_pid_file()
    keep_system_awake()

    try:
        if Config.MODE != "ROBINHOOD_AGENTIC":
            logger.warning(
                "MOST-only loop stopped: Config.MODE is not a live mode"
            )
            alerts.agent_status(
                "STOPPED",
                "Config.MODE is not ROBINHOOD_AGENTIC",
            )
            return

        last_loop_at = None

        while True:
            now = market_time()

            if not Config.session_allows_day(now):
                logger.info(
                    "MOST-only loop stopped | "
                    f"outside configured trading days | "
                    f"market_hours={Config.ROBINHOOD_MARKET_HOURS} | "
                    f"{now.strftime('%Y-%m-%d %H:%M:%S %Z')}"
                )
                alerts.agent_status(
                    "STOPPED",
                    "Outside configured trading days | "
                    f"MarketHours={Config.ROBINHOOD_MARKET_HOURS}",
                )
                break

            if past_loop_stop(now):
                try:
                    report_agent = create_report_agent()
                    report_agent.send_daily_report(report_day=now.date())
                    if should_send_weekly_report(now):
                        report_agent.send_weekly_report(week_end_day=now.date())
                except Exception as exc:
                    logger.error(
                        f"MOST-only report failed: {type(exc).__name__}: {exc}"
                    )
                    alerts.agent_status(
                        "ERROR",
                        f"MOST-only report failed: {type(exc).__name__}: {exc}",
                    )
                logger.info(f"MOST-only loop stopped | {now.strftime('%H:%M:%S %Z')}")
                alerts.agent_status(
                    "STOPPED",
                    f"After market window | {now.strftime('%H:%M:%S %Z')}",
                )
                break

            if last_loop_at is not None:
                gap_seconds = (now - last_loop_at).total_seconds()
                if gap_seconds > POLL_SECONDS * 2 and within_execution_window(now):
                    message = f"Loop gap detected | gap={int(gap_seconds)}s"
                    logger.warning(message)
                    alerts.agent_status("WARNING", message)
            last_loop_at = now

            if should_skip_weekend(now):
                logger.info("Weekend - MOST-only loop sleeping 1h")
                time.sleep(3600)
                continue

            if within_execution_window(now):
                logger.info(f"MOST-only tick | {now.strftime('%Y-%m-%d %H:%M:%S %Z')}")
                try:
                    run_most_only_live.main()
                except Exception as exc:
                    logger.error(f"MOST-only tick failed: {type(exc).__name__}: {exc}")
                    alerts.agent_status("ERROR", f"{type(exc).__name__}: {exc}")
                wait_until_next_poll()
            else:
                logger.info(
                    f"Inside process buffer; outside execution window | "
                    f"{now.strftime('%H:%M:%S %Z')}"
                )
                time.sleep(60)
    finally:
        clear_pid_file()
        allow_system_sleep()


if __name__ == "__main__":
    main()
