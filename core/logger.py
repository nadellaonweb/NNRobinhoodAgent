import sys
from pathlib import Path
from loguru import logger


def setup_logger():
    Path("logs").mkdir(exist_ok=True)

    logger.remove()

    logger.add(
        sys.stdout,
        level="INFO",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}",
        backtrace=False,
        diagnose=False,
    )

    logger.add(
        "logs/naga_trade_agent.log",
        rotation="10 MB",
        retention="30 days",
        level="DEBUG",
        format="{time} | {level} | {message}",
        backtrace=False,
        diagnose=False,
    )

    return logger
