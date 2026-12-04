import hashlib
import os
import re
import subprocess
from datetime import datetime, time, timedelta
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

load_dotenv()

TICKER_STOP_WORDS = {
    "A",
    "AM",
    "AN",
    "AND",
    "ARE",
    "AS",
    "AT",
    "BODY",
    "BUY",
    "CSS",
    "CRYPTO",
    "DAILY",
    "DIV",
    "EMA",
    "FLOATS",
    "FOR",
    "FROM",
    "FUTURES",
    "HEADER",
    "HEAD",
    "HTML",
    "ID",
    "IN",
    "IPO",
    "IS",
    "LEVEL",
    "JS",
    "LONG",
    "LOW",
    "MA",
    "MARKET",
    "MOVERS",
    "NEWS",
    "OF",
    "ON",
    "OR",
    "PRE",
    "PLAY",
    "RIP",
    "S",
    "SELL",
    "SHEET",
    "SHORT",
    "SPAN",
    "STYLE",
    "SUMMARY",
    "TABLE",
    "TENET",
    "TEST",
    "TD",
    "THE",
    "TH",
    "TICKER",
    "TIME",
    "TRADEGROUP",
    "TRADING",
    "TR",
    "VIEW",
    "WAKEUP",
    "WATCH",
    "WATCHLIST",
    "AUGUST",
    "DAY2",
    "DAY3",
    "DAY",
    "DAYT",
}

RIPSTER_SHEET_IMAGE_PATTERNS = (
    "NEWS_PLAY",
    "DAY2",
    "DAY_2",
    "DAY3",
    "DAY_3",
    "DAY2_DAY3",
    "DAY_2_DAY_3",
    "1_34",
)
RIPSTER_LOCAL_IMAGE_EXTENSIONS = {
    ".gif",
    ".jpeg",
    ".jpg",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}

OCR_TICKER_STOP_WORDS = (TICKER_STOP_WORDS - {"A", "MA"}) | {
    "ABOVE",
    "ACC",
    "ADDS",
    "AFTER",
    "AL",
    "ALL",
    "ALLOC",
    "ASSETS",
    "ATH",
    "ATM",
    "AVOID",
    "BEARISH",
    "BEATS",
    "BELOW",
    "BIAS",
    "BOTH",
    "BOUNCE",
    "BREAK",
    "BREAKOUT",
    "BULLISH",
    "BUT",
    "BY",
    "CAN",
    "CATALYST",
    "CLOUD",
    "CONS",
    "CRAP",
    "CURL",
    "CURLS",
    "CUS",
    "DAYS",
    "DEALS",
    "DEBT",
    "DMTF",
    "DOUBLE",
    "DOWNG",
    "EARN",
    "ENTRY",
    "EPS",
    "EXIT",
    "EXITS",
    "FAILS",
    "FILES",
    "FO",
    "FUND",
    "FY26",
    "FY27",
    "GAME",
    "GAP",
    "GPUS",
    "GROUP",
    "GUIDES",
    "HIGH",
    "HIGHS",
    "HOLDS",
    "IF",
    "JULY",
    "KET",
    "LINE",
    "LONGS",
    "LOOK",
    "LOWS",
    "MAGNET",
    "MEDIA",
    "MID",
    "MISS",
    "MISSES",
    "MOVED",
    "MTF",
    "MTFS",
    "NEW",
    "NGS",
    "NO",
    "NOT",
    "NOTES",
    "ONLY",
    "OVER",
    "PDC",
    "PDH",
    "PDL",
    "PLAN",
    "PIVOT",
    "PML",
    "PMH",
    "POPS",
    "PORT",
    "PPI",
    "PSYCH",
    "PT",
    "Q1",
    "Q2",
    "Q3",
    "RAISED",
    "RAISES",
    "REMAIN",
    "REJECT",
    "RESISTANCE",
    "REV",
    "REVAMP",
    "REVS",
    "RISE",
    "RISES",
    "RULES",
    "SALES",
    "SAME",
    "SAYS",
    "SETUP",
    "SETUPS",
    "SHORT",
    "SIZE",
    "SO",
    "STATUS",
    "STAY",
    "STOCKS",
    "SUPPORT",
    "TECHNIC",
    "TIMES",
    "TO",
    "TOP",
    "TRADE",
    "UNDER",
    "UNLESS",
    "UP",
    "USE",
    "VIABLE",
    "VS",
    "WATCH",
    "WE",
    "WEAKEN",
    "WEIGHS",
    "WITH",
    "X",
    "YES",
    "YEST",
    "YOY",
}

OCR_TICKER_CORRECTIONS = {
    "EOPT": "EQPT",
    "FSLRR": "FSLR",
    "LODA": "LQDA",
    "Q00": "QQQ",
    "TEMR": "TEM",
    "TSMR": "TSM",
}


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data: str):
        self.parts.append(data)

    def text(self) -> str:
        return " ".join(self.parts)


class TableCellExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._cell_parts = None
        self.cells = []

    def handle_starttag(self, tag: str, attrs):
        if tag.lower() in {"td", "th"}:
            self._cell_parts = []

    def handle_data(self, data: str):
        if self._cell_parts is not None:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str):
        if tag.lower() not in {"td", "th"} or self._cell_parts is None:
            return
        value = " ".join(self._cell_parts).strip()
        if value:
            self.cells.append(value)
        self._cell_parts = None


class ImageExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = []

    def handle_starttag(self, tag: str, attrs):
        if tag.lower() != "img":
            return
        self.images.append(dict(attrs))


def secret_value(name: str) -> str | None:
    value = os.getenv(name)
    if value and not value.strip().startswith("export "):
        return value

    service = os.getenv("KEYCHAIN_SERVICE", "NNRobinhoodAgent")
    try:
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-s",
                service,
                "-a",
                name,
                "-w",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return None

    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def csv_values(name: str, default: list[str]) -> list[str]:
    value = os.getenv(name)
    if not value:
        return list(default)
    return [item.strip().upper() for item in value.split(",") if item.strip()]


def extract_tickers_from_text(text: str) -> list[str]:
    symbols = []
    for match in re.findall(r"\b[A-Z][A-Z0-9.]{0,5}\b", text.upper()):
        symbol = match.strip(".")
        if (
            symbol
            and not symbol.isdigit()
            and symbol not in TICKER_STOP_WORDS
            and symbol not in symbols
        ):
            symbols.append(symbol)
    return symbols


def clean_ocr_ticker_symbol(symbol: str) -> str:
    symbol = symbol.strip(".").upper()
    symbol = OCR_TICKER_CORRECTIONS.get(symbol, symbol)
    if not symbol or symbol.isdigit() or symbol in OCR_TICKER_STOP_WORDS:
        return ""
    return symbol


def ocr_ticker_candidates(value: str) -> list[str]:
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9.]{0,5}", value):
        return [value]
    if re.fullmatch(
        r"[A-Za-z][A-Za-z0-9.]{0,5}\s*-\s*[A-Za-z][A-Za-z0-9.]{0,5}",
        value,
    ):
        return re.split(r"\s*-\s*", value)
    return []


def leading_ocr_ticker_block(text: str) -> list[str]:
    symbols = []
    started = False
    for line in text.splitlines():
        value = line.strip().replace("$", "")
        if not value:
            continue
        if re.search(r"\b\d{2}-\d{2}-\d{4}\b", value):
            break

        found_symbol = False
        for candidate in ocr_ticker_candidates(value):
            symbol = clean_ocr_ticker_symbol(candidate)
            if symbol:
                found_symbol = True
                started = True
                if symbol not in symbols:
                    symbols.append(symbol)

        if started and not found_symbol:
            break
    return symbols if len(symbols) >= 3 else []


def extract_tickers_from_ocr_text(text: str) -> list[str]:
    leading_symbols = leading_ocr_ticker_block(text)
    if len(leading_symbols) >= 8:
        return leading_symbols

    symbols = []
    has_sheet_date = bool(re.search(r"\b\d{2}-\d{2}-\d{4}\b", text))
    seen_sheet_date = False
    for line in text.splitlines():
        value = line.strip().replace("$", "")
        if not value:
            continue
        if re.search(r"\b\d{2}-\d{2}-\d{4}\b", value):
            seen_sheet_date = True
            continue
        if has_sheet_date and not seen_sheet_date:
            continue

        for candidate in ocr_ticker_candidates(value):
            symbol = clean_ocr_ticker_symbol(candidate)
            if symbol and symbol not in symbols:
                symbols.append(symbol)
    if leading_symbols:
        return leading_symbols + [
            symbol for symbol in symbols if symbol not in leading_symbols
        ]
    return symbols


def extract_tickers_from_html(text: str) -> list[str]:
    table_parser = TableCellExtractor()
    table_parser.feed(text)
    table_symbols = []
    for cell in table_parser.cells:
        for candidate in ocr_ticker_candidates(cell.replace("$", "")):
            symbol = clean_ocr_ticker_symbol(candidate)
            if symbol and symbol not in table_symbols:
                table_symbols.append(symbol)
    if table_symbols:
        return table_symbols

    parser = TextExtractor()
    parser.feed(text)
    return extract_tickers_from_text(parser.text())


def ripster_sheet_image_urls(text: str) -> list[str]:
    parser = ImageExtractor()
    parser.feed(text)
    urls = []
    for image in parser.images:
        src = image.get("src")
        if not src:
            continue
        filename = image.get("data-filename") or Path(src).name
        haystack = f"{filename} {src}".upper().replace(" ", "_")
        named_sheet = any(
            pattern in haystack for pattern in RIPSTER_SHEET_IMAGE_PATTERNS
        )
        numbered_sheet = re.search(r"(^|_)1_\d+_", haystack)
        if named_sheet or numbered_sheet:
            if src not in urls:
                urls.append(src)
    return urls


def cached_image_path(url: str, cache_dir: str) -> Path:
    suffix = Path(url.split("?", maxsplit=1)[0]).suffix or ".png"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return Path(cache_dir) / f"{digest}{suffix}"


def download_image(url: str, cache_dir: str) -> Path | None:
    path = cached_image_path(url, cache_dir)
    if path.exists() and path.stat().st_size > 0:
        return path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        path.write_bytes(response.content)
        return path
    except Exception:
        return None


def ocr_image_paths(paths: list[Path], timeout_seconds: int = 90) -> str:
    if not paths:
        return ""
    swift = Path("/usr/bin/swift")
    script = Path("scripts/macos_vision_ocr.swift")
    if not swift.exists() or not script.exists():
        return ""
    try:
        result = subprocess.run(
            [str(swift), str(script), *[str(path) for path in paths]],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def extract_tickers_from_ripster_sheet_images(
    text: str,
    cache_dir: str = "results/ripster_ticker_ocr",
) -> list[str]:
    image_paths = []
    for url in ripster_sheet_image_urls(text):
        image_path = download_image(url, cache_dir)
        if image_path:
            image_paths.append(image_path)
    return extract_tickers_from_ocr_text(ocr_image_paths(image_paths))


def _clock_time(value: str) -> time:
    hour, minute = value.split(":", maxsplit=1)
    return time(int(hour), int(minute))


def _previous_weekday(day):
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def current_date_patterns(
    timezone: str = "America/New_York",
    day_start: str = "09:30",
    now: datetime | None = None,
) -> list[str]:
    tz = ZoneInfo(timezone)
    current = now or datetime.now(tz)
    if current.tzinfo is None:
        current = current.replace(tzinfo=tz)
    else:
        current = current.astimezone(tz)

    today = current.date()
    if current.weekday() >= 5:
        today = _previous_weekday(today)
    elif current.time() < _clock_time(day_start):
        today = _previous_weekday(today - timedelta(days=1))

    return [
        today.strftime("%Y-%m-%d"),
        today.strftime("%m-%d-%Y"),
    ]


def html_tickers_from_dir(
    path: str,
    date_patterns: list[str] | None = None,
    image_cache_dir: str = "results/ripster_ticker_ocr",
) -> list[str]:
    source_dir = Path(path)
    if not source_dir.exists():
        return []

    date_patterns = date_patterns or current_date_patterns()
    symbols = []
    for html_path in sorted(source_dir.glob("*.htm*")):
        if not html_path.is_file():
            continue
        if not any(date_pattern in html_path.name for date_pattern in date_patterns):
            continue
        try:
            text = html_path.read_text()
            html_symbols = extract_tickers_from_html(text)
            if not html_symbols:
                html_symbols = extract_tickers_from_ripster_sheet_images(
                    text,
                    cache_dir=image_cache_dir,
                )
            for symbol in html_symbols:
                if symbol not in symbols:
                    symbols.append(symbol)
        except OSError:
            continue
    return symbols


def local_image_tickers_from_dir(
    path: str,
    date_patterns: list[str] | None = None,
) -> list[str]:
    source_dir = Path(path)
    if not source_dir.exists():
        return []

    date_patterns = date_patterns or current_date_patterns()
    image_paths = []
    for image_path in sorted(source_dir.iterdir()):
        if not image_path.is_file():
            continue
        if image_path.suffix.lower() not in RIPSTER_LOCAL_IMAGE_EXTENSIONS:
            continue
        if any(date_pattern in image_path.name for date_pattern in date_patterns):
            image_paths.append(image_path)

    return extract_tickers_from_ocr_text(ocr_image_paths(image_paths))


def ripster_source_files_from_dir(
    path: str,
    date_patterns: list[str] | None = None,
) -> list[Path]:
    source_dir = Path(path)
    if not source_dir.exists():
        return []

    date_patterns = date_patterns or current_date_patterns()
    source_paths = []
    for source_path in sorted(source_dir.iterdir()):
        if not source_path.is_file():
            continue
        suffix = source_path.suffix.lower()
        if suffix not in {".htm", ".html"} | RIPSTER_LOCAL_IMAGE_EXTENSIONS:
            continue
        if any(date_pattern in source_path.name for date_pattern in date_patterns):
            source_paths.append(source_path)
    return source_paths


class Config:
    MODE = os.getenv("MODE", "ROBINHOOD_AGENTIC").upper()
    BROKER = os.getenv("BROKER", "ROBINHOOD").upper()

    ALLOW_LIVE_TRADING = os.getenv("ALLOW_LIVE_TRADING", "false").lower() == "true"
    ALLOW_ORDER_TEST = os.getenv("ALLOW_ORDER_TEST", "false").lower() == "true"

    ROBINHOOD_MCP_URL = os.getenv(
        "ROBINHOOD_MCP_URL",
        "https://agent.robinhood.com/mcp/trading",
    )
    KEYCHAIN_SERVICE = os.getenv("KEYCHAIN_SERVICE", "NNRobinhoodAgent")
    ROBINHOOD_MCP_TOKEN = (
        secret_value("ROBINHOOD_MCP_TOKEN")
        or secret_value("ROBINHOOD_MCP_ACCESS_TOKEN")
    )
    ROBINHOOD_ACCOUNT_NUMBER = secret_value("ROBINHOOD_ACCOUNT_NUMBER")
    ROBINHOOD_ORDER_MODE = os.getenv("ROBINHOOD_ORDER_MODE", "DISABLED").upper()
    ROBINHOOD_MARKET_HOURS = os.getenv(
        "ROBINHOOD_MARKET_HOURS",
        "regular_hours",
    ).lower()
    RIPSTER_MARKET_HOURS = os.getenv(
        "RIPSTER_MARKET_HOURS",
        "regular_hours",
    ).lower()
    RIPSTER_DATA_MARKET_HOURS = os.getenv(
        "RIPSTER_DATA_MARKET_HOURS",
        "all_day_hours",
    ).lower()
    ROBINHOOD_EXTEND_CLOSE_ORDERS = os.getenv(
        "ROBINHOOD_EXTEND_CLOSE_ORDERS",
        "true",
    ).lower() == "true"

    TIMEFRAME = "5Min"
    BACKTEST_DAYS = 180
    LIVE_LOOKBACK_DAYS = 4
    REGIME_LOOKBACK_DAYS = 60

    MARKET_TIMEZONE = "America/New_York"
    TRADE_START = "09:30"
    FORCE_CLOSE = "16:00"
    LIVE_LOOP_STOP = "16:05"
    ROBINHOOD_SESSION_WINDOWS = {
        "regular_hours": {
            "start": "09:00",
            "data_start": "09:30",
            "data_end": "16:00",
            "order_stop": "16:05",
            "loop_stop": "16:30",
            "data_bounds": "regular",
            "weekends": False,
        },
        "extended_hours": {
            "start": "04:00",
            "data_start": "04:00",
            "data_end": "20:00",
            "order_stop": "20:05",
            "loop_stop": "20:05",
            "data_bounds": "extended",
            "weekends": False,
        },
        "all_day_hours": {
            "start": "00:00",
            "data_start": "00:00",
            "data_end": "23:59",
            "order_stop": "23:59",
            "loop_stop": "23:59",
            "data_bounds": "24_5",
            "weekends": "sunday_evening",
        },
    }

    MOST_SYMBOLS = ["SOXL", "TSLL", "TECL", "NVDL"]
    DEFAULT_RIPSTER_SYMBOLS = ["SPY", "QQQ", "IWM", "BRK.B", "AAPL", "MSFT", "META", "TSLA", "GOOGL", "NVDA", "AMZN"]
    RIPSTER_ALERTS_ENABLED = os.getenv(
        "RIPSTER_ALERTS_ENABLED",
        "false",
    ).lower() == "true"
    RIPSTER_ORDER_MODE = os.getenv("RIPSTER_ORDER_MODE", "ALERT_ONLY").upper()
    RIPSTER_SYMBOLS = csv_values("RIPSTER_SYMBOLS", DEFAULT_RIPSTER_SYMBOLS)
    RIPSTER_TICKER_HTML_DIR = os.getenv(
        "RIPSTER_TICKER_HTML_DIR",
        "ticker_sources/ripster_html",
    )
    RIPSTER_TICKER_SOURCE_DAY_START = os.getenv(
        "RIPSTER_TICKER_SOURCE_DAY_START",
        "04:00",
    )
    RIPSTER_TICKER_IMAGE_CACHE_DIR = os.getenv(
        "RIPSTER_TICKER_IMAGE_CACHE_DIR",
        "results/ripster_ticker_ocr",
    )
    RIPSTER_TIMEFRAME = os.getenv("RIPSTER_TIMEFRAME", "10Min")
    RIPSTER_MA_TYPE = os.getenv("RIPSTER_MA_TYPE", "EMA").upper()
    RIPSTER_SOURCE = os.getenv("RIPSTER_SOURCE", "hl2").lower()
    RIPSTER_SIGNAL_CLOUD = os.getenv("RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")
    RIPSTER_CONFIRM_ON_CLOSE = os.getenv(
        "RIPSTER_CONFIRM_ON_CLOSE",
        "true",
    ).lower() == "true"
    RIPSTER_BACKTEST_INITIAL_CASH = float(
        os.getenv("RIPSTER_BACKTEST_INITIAL_CASH", "30000")
    )
    RIPSTER_BACKTEST_POSITION_FRACTION = float(
        os.getenv("RIPSTER_BACKTEST_POSITION_FRACTION", "0.25")
    )
    REGIME_FILTER_SYMBOL = "QQQ"
    REGIME_FAST_EMA = 20
    REGIME_SLOW_EMA = 50

    MAX_TRADES_PER_DAY = 0
    MOST_LIVE_CAPITAL_CAP = 30000
    MOST_MAX_POSITION_VALUE = None
    MOST_POSITION_FRACTION = 0.25
    MOST_ORDER_SIZE = int(os.getenv("MOST_ORDER_SIZE", "1"))

    EMA_FAST = 9
    EMA_SLOW = 21
    ENTRY_EMA_PERIOD = 50
    ATR_PERIOD = 14
    ADX_PERIOD = 14
    VOLUME_MA_PERIOD = 20

    MOST_SOURCE = "close"
    MOST_MA_TYPE = "EMA"
    MOST_PERIOD = 3
    MOST_PERCENT = float(os.getenv("MOST_PERCENT", "2.5"))
    MOST_ENTRY_EMA_FILTER_ENABLED = os.getenv(
        "MOST_ENTRY_EMA_FILTER_ENABLED",
        "true",
    ).lower() == "true"
    MOST_CARRYOVER_BUY_ENABLED = os.getenv(
        "MOST_CARRYOVER_BUY_ENABLED",
        "false",
    ).lower() == "true"
    MOST_LOWER_LOW_FILTER_ENABLED = os.getenv(
        "MOST_LOWER_LOW_FILTER_ENABLED",
        "true",
    ).lower() == "true"
    MOST_LOWER_LOW_SWING_LEFT_BARS = 2
    MOST_LOWER_LOW_SWING_RIGHT_BARS = 2

    SYMBOL_SETTINGS = {
        "SOXL": {
            "TIMEFRAME": "5Min",
        },
        "TSLL": {
            "TIMEFRAME": "5Min",
        },
        "TECL": {
            "TIMEFRAME": "5Min",
        },
        "NVDL": {
            "TIMEFRAME": "5Min",
        },
    }

    SEND_BACKTEST_DISCORD_ALERTS = True

    @classmethod
    def validate_security(cls):
        if cls.MODE not in {"BACKTEST", "ROBINHOOD_AGENTIC"}:
            raise RuntimeError(
                "Blocked unsafe MODE="
                f"{cls.MODE}. Allowed modes: BACKTEST, ROBINHOOD_AGENTIC."
            )

        if cls.BROKER != "ROBINHOOD":
            raise RuntimeError(
                f"Blocked unsupported BROKER={cls.BROKER}. Allowed broker: ROBINHOOD."
            )

        if cls.ROBINHOOD_ORDER_MODE not in {"DISABLED", "REVIEW", "ENABLED"}:
            raise RuntimeError(
                "Blocked unsupported ROBINHOOD_ORDER_MODE="
                f"{cls.ROBINHOOD_ORDER_MODE}. Allowed modes: DISABLED, REVIEW, ENABLED."
            )

        if cls.ROBINHOOD_MARKET_HOURS not in cls.ROBINHOOD_SESSION_WINDOWS:
            raise RuntimeError(
                "Blocked unsupported ROBINHOOD_MARKET_HOURS="
                f"{cls.ROBINHOOD_MARKET_HOURS}. Allowed values: "
                "regular_hours, extended_hours, all_day_hours."
            )

        if cls.BROKER == "ROBINHOOD" and cls.ROBINHOOD_ORDER_MODE == "ENABLED":
            if cls.MODE != "ROBINHOOD_AGENTIC":
                raise RuntimeError(
                    "ROBINHOOD_ORDER_MODE=ENABLED requires MODE=ROBINHOOD_AGENTIC."
                )
            if not cls.ALLOW_LIVE_TRADING:
                raise RuntimeError(
                    "Robinhood order placement is disabled. Set ALLOW_LIVE_TRADING=true "
                    "only when you intend to allow real orders."
                )

    @classmethod
    def validate_ripster_alert_security(cls):
        if cls.MODE not in {"BACKTEST", "ROBINHOOD_AGENTIC"}:
            raise RuntimeError(
                "Blocked unsafe MODE="
                f"{cls.MODE}. Allowed modes: BACKTEST, ROBINHOOD_AGENTIC."
            )

        if cls.BROKER != "ROBINHOOD":
            raise RuntimeError(
                f"Blocked unsupported BROKER={cls.BROKER}. Allowed broker: ROBINHOOD."
            )

        if cls.ROBINHOOD_MARKET_HOURS not in cls.ROBINHOOD_SESSION_WINDOWS:
            raise RuntimeError(
                "Blocked unsupported ROBINHOOD_MARKET_HOURS="
                f"{cls.ROBINHOOD_MARKET_HOURS}. Allowed values: "
                "regular_hours, extended_hours, all_day_hours."
            )
        if cls.RIPSTER_MARKET_HOURS not in cls.ROBINHOOD_SESSION_WINDOWS:
            raise RuntimeError(
                "Blocked unsupported RIPSTER_MARKET_HOURS="
                f"{cls.RIPSTER_MARKET_HOURS}. Allowed values: "
                "regular_hours, extended_hours, all_day_hours."
            )
        if cls.RIPSTER_DATA_MARKET_HOURS not in cls.ROBINHOOD_SESSION_WINDOWS:
            raise RuntimeError(
                "Blocked unsupported RIPSTER_DATA_MARKET_HOURS="
                f"{cls.RIPSTER_DATA_MARKET_HOURS}. Allowed values: "
                "regular_hours, extended_hours, all_day_hours."
            )

        if cls.RIPSTER_ORDER_MODE != "ALERT_ONLY":
            raise RuntimeError(
                "Ripster EMA Cloud is alert-only for now. "
                f"Blocked RIPSTER_ORDER_MODE={cls.RIPSTER_ORDER_MODE}."
            )

    @classmethod
    def most_symbols(cls) -> list[str]:
        return list(cls.MOST_SYMBOLS)

    @classmethod
    def ripster_symbols(cls) -> list[str]:
        source_symbols = cls.ripster_source_symbols()
        if source_symbols:
            return source_symbols
        return list(cls.RIPSTER_SYMBOLS)

    @classmethod
    def ripster_source_symbols(cls, now: datetime | None = None) -> list[str]:
        date_patterns = current_date_patterns(
            cls.MARKET_TIMEZONE,
            cls.RIPSTER_TICKER_SOURCE_DAY_START,
            now=now,
        )
        html_symbols = html_tickers_from_dir(
            cls.RIPSTER_TICKER_HTML_DIR,
            date_patterns,
            cls.RIPSTER_TICKER_IMAGE_CACHE_DIR,
        )
        if html_symbols:
            return html_symbols
        local_image_symbols = local_image_tickers_from_dir(
            cls.RIPSTER_TICKER_HTML_DIR,
            date_patterns,
        )
        if local_image_symbols:
            return local_image_symbols
        return []

    @classmethod
    def ripster_source_files(cls, now: datetime | None = None) -> list[Path]:
        date_patterns = current_date_patterns(
            cls.MARKET_TIMEZONE,
            cls.RIPSTER_TICKER_SOURCE_DAY_START,
            now=now,
        )
        return ripster_source_files_from_dir(cls.RIPSTER_TICKER_HTML_DIR, date_patterns)

    @classmethod
    def session_window(cls, market_hours: str | None = None) -> dict:
        return cls.ROBINHOOD_SESSION_WINDOWS[
            market_hours or cls.ROBINHOOD_MARKET_HOURS
        ]

    @classmethod
    def session_start(cls, market_hours: str | None = None) -> str:
        return cls.session_window(market_hours)["start"]

    @classmethod
    def session_data_start(cls, market_hours: str | None = None) -> str:
        return cls.session_window(market_hours).get(
            "data_start",
            cls.session_start(market_hours),
        )

    @classmethod
    def weekday_for(cls, day) -> int:
        return day.weekday() if hasattr(day, "weekday") else 0

    @classmethod
    def session_start_for_day(cls, day, market_hours: str | None = None) -> str:
        weekday = cls.weekday_for(day)
        selected_market_hours = market_hours or cls.ROBINHOOD_MARKET_HOURS
        if cls.BROKER == "ROBINHOOD" and selected_market_hours == "all_day_hours":
            if weekday == 6:
                return "20:00"
        return cls.session_start(selected_market_hours)

    @classmethod
    def session_data_start_for_day(cls, day, market_hours: str | None = None) -> str:
        weekday = cls.weekday_for(day)
        selected_market_hours = market_hours or cls.ROBINHOOD_MARKET_HOURS
        if cls.BROKER == "ROBINHOOD" and selected_market_hours == "all_day_hours":
            if weekday == 6:
                return "20:00"
        return cls.session_data_start(selected_market_hours)

    @classmethod
    def session_data_end(cls, market_hours: str | None = None) -> str:
        return cls.session_window(market_hours)["data_end"]

    @classmethod
    def session_data_end_for_day(cls, day, market_hours: str | None = None) -> str:
        weekday = cls.weekday_for(day)
        selected_market_hours = market_hours or cls.ROBINHOOD_MARKET_HOURS
        if cls.BROKER == "ROBINHOOD" and selected_market_hours == "all_day_hours":
            if weekday == 4:
                return "20:00"
        return cls.session_data_end(selected_market_hours)

    @classmethod
    def session_loop_stop(cls, market_hours: str | None = None) -> str:
        return cls.session_window(market_hours)["loop_stop"]

    @classmethod
    def session_order_stop(cls, market_hours: str | None = None) -> str:
        return cls.session_window(market_hours).get(
            "order_stop",
            cls.session_loop_stop(market_hours),
        )

    @classmethod
    def session_loop_stop_for_day(cls, day, market_hours: str | None = None) -> str:
        weekday = cls.weekday_for(day)
        selected_market_hours = market_hours or cls.ROBINHOOD_MARKET_HOURS
        if cls.BROKER == "ROBINHOOD" and selected_market_hours == "all_day_hours":
            if weekday == 4:
                return "20:05"
        return cls.session_loop_stop(selected_market_hours)

    @classmethod
    def session_order_stop_for_day(cls, day, market_hours: str | None = None) -> str:
        weekday = cls.weekday_for(day)
        selected_market_hours = market_hours or cls.ROBINHOOD_MARKET_HOURS
        if cls.BROKER == "ROBINHOOD" and selected_market_hours == "all_day_hours":
            if weekday == 4:
                return "20:05"
        return cls.session_order_stop(selected_market_hours)

    @classmethod
    def robinhood_data_bounds(cls, market_hours: str | None = None) -> str:
        return cls.session_window(market_hours)["data_bounds"]

    @classmethod
    def ripster_data_bounds(cls) -> str:
        return cls.robinhood_data_bounds(cls.RIPSTER_DATA_MARKET_HOURS)

    @classmethod
    def session_allows_day(cls, day, market_hours: str | None = None) -> bool:
        weekday = cls.weekday_for(day)
        weekend_policy = cls.session_window(market_hours).get("weekends", False)
        if weekend_policy is True:
            return True
        if weekend_policy == "sunday_evening":
            return weekday != 5
        return weekday < 5

    @classmethod
    def most_percent_for_symbol(cls, symbol: str) -> float:
        return float(
            cls.SYMBOL_SETTINGS.get(symbol, {}).get("MOST_PERCENT", cls.MOST_PERCENT)
        )

    @classmethod
    def timeframe_for_symbol(cls, symbol: str) -> str:
        return str(
            cls.SYMBOL_SETTINGS.get(symbol, {}).get("TIMEFRAME", cls.TIMEFRAME)
        )

    @classmethod
    def ripster_timeframe_for_symbol(cls, symbol: str) -> str:
        return str(cls.RIPSTER_TIMEFRAME)

    @classmethod
    def order_size_for_symbol(cls, symbol: str) -> int:
        return int(
            cls.SYMBOL_SETTINGS.get(symbol, {}).get("ORDER_SIZE", cls.MOST_ORDER_SIZE)
        )
