from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import core.config as config
from core.config import (
    Config,
    current_date_patterns,
    extract_tickers_from_ocr_text,
    extract_tickers_from_html,
    html_tickers_from_dir,
    local_image_tickers_from_dir,
    ripster_sheet_image_urls,
)


def test_ripster_symbols_are_independent_from_most_symbols(monkeypatch):
    monkeypatch.setattr(Config, "MOST_SYMBOLS", ["MOST"])
    monkeypatch.setattr(Config, "RIPSTER_SYMBOLS", ["RIP"])
    monkeypatch.setattr(Config, "RIPSTER_TICKER_HTML_DIR", "missing-test-folder")

    assert Config.most_symbols() == ["MOST"]
    assert Config.ripster_symbols() == ["RIP"]


def test_ripster_symbols_can_come_from_html_folder(tmp_path, monkeypatch):
    source_dir = tmp_path / "ripster_html"
    source_dir.mkdir()
    (source_dir / "watchlist_2026-08-11.html").write_text(
        """
<html>
  <body>
    <table>
      <tr><th>Ticker</th></tr>
      <tr><td>OLD</td></tr>
    </table>
  </body>
</html>
""".strip()
    )
    (source_dir / "watchlist_2026-08-12.html").write_text(
        """
<html>
  <body>
    <table>
      <tr><th>Ticker</th></tr>
      <tr><td>NBIS</td></tr>
      <tr><td>LITE</td></tr>
      <tr><td>SOXL</td></tr>
    </table>
  </body>
</html>
""".strip()
    )
    monkeypatch.setattr(Config, "RIPSTER_SYMBOLS", ["FALLBACK"])
    monkeypatch.setattr(Config, "RIPSTER_TICKER_HTML_DIR", str(source_dir))
    monkeypatch.setattr(
        config,
        "current_date_patterns",
        lambda *args, **kwargs: ["2026-08-12", "08-12-2026"],
    )

    assert Config.ripster_symbols() == ["NBIS", "LITE", "SOXL"]


def test_ripster_symbols_can_come_from_current_date_mm_dd_yyyy_file(
    tmp_path,
    monkeypatch,
):
    source_dir = tmp_path / "ripster_html"
    source_dir.mkdir()
    (source_dir / "08-12-2026.html").write_text("<html><body>NBIS LITE</body></html>")
    monkeypatch.setattr(Config, "RIPSTER_SYMBOLS", ["FALLBACK"])
    monkeypatch.setattr(Config, "RIPSTER_TICKER_HTML_DIR", str(source_dir))
    monkeypatch.setattr(
        config,
        "current_date_patterns",
        lambda *args, **kwargs: ["2026-08-12", "08-12-2026"],
    )

    assert Config.ripster_symbols() == ["NBIS", "LITE"]


def test_ripster_html_table_cells_can_include_ma_ticker():
    html = """
<html>
  <body>
    <table>
      <tr><th>Ticker</th><th>Catalyst</th></tr>
      <tr><td>V</td><td>Yes</td></tr>
      <tr><td>MA</td><td>Yes</td></tr>
    </table>
  </body>
</html>
""".strip()

    assert extract_tickers_from_html(html) == ["V", "MA"]


def test_ripster_symbols_fall_back_when_no_current_date_html_file(
    tmp_path,
    monkeypatch,
):
    source_dir = tmp_path / "ripster_html"
    source_dir.mkdir()
    (source_dir / "watchlist_2026-08-11.html").write_text(
        "<html><body>NBIS LITE</body></html>"
    )
    monkeypatch.setattr(Config, "RIPSTER_SYMBOLS", ["FALLBACK"])
    monkeypatch.setattr(Config, "RIPSTER_TICKER_HTML_DIR", str(source_dir))
    monkeypatch.setattr(
        config,
        "current_date_patterns",
        lambda *args, **kwargs: ["2026-08-12", "08-12-2026"],
    )

    assert Config.ripster_symbols() == ["FALLBACK"]


def test_current_date_patterns_roll_after_market_open():
    timezone = "America/New_York"
    now = datetime(2026, 8, 12, 9, 30, tzinfo=ZoneInfo(timezone))

    assert current_date_patterns(timezone, now=now) == ["2026-08-12", "08-12-2026"]


def test_current_date_patterns_use_prior_trading_day_before_market_open():
    timezone = "America/New_York"
    now = datetime(2026, 8, 12, 9, 29, tzinfo=ZoneInfo(timezone))

    assert current_date_patterns(timezone, now=now) == ["2026-08-11", "08-11-2026"]


def test_current_date_patterns_skip_weekend_before_monday_market_open():
    timezone = "America/New_York"
    now = datetime(2026, 8, 17, 9, 29, tzinfo=ZoneInfo(timezone))

    assert current_date_patterns(timezone, now=now) == ["2026-08-14", "08-14-2026"]


def test_ripster_symbols_fall_back_when_html_folder_is_empty(tmp_path, monkeypatch):
    source_dir = tmp_path / "ripster_html"
    source_dir.mkdir()
    monkeypatch.setattr(Config, "RIPSTER_SYMBOLS", ["NBIS"])
    monkeypatch.setattr(Config, "RIPSTER_TICKER_HTML_DIR", str(source_dir))

    assert Config.ripster_symbols() == ["NBIS"]


def test_image_only_watchlist_html_does_not_emit_title_words():
    html = """
<p>
  <a href="https://www.tradingview.com/watchlists/342423276/">
    Tenet Trading View Watchlist August-12-2026
  </a>
</p>
<p>
  <img src="https://example.com/Daily_Sheet.png" data-filename="Daily Sheet.png">
</p>
""".strip()

    assert extract_tickers_from_html(html) == []


def test_ripster_sheet_image_urls_only_select_news_and_day2_day3_images():
    html = """
<p><img src="https://example.com/NEWS_PLAY_NEW_TEMPLATE.png" data-filename="NEWS_PLAY_NEW_TEMPLATE.png"></p>
<p><img src="https://example.com/1_34_.png" data-filename="1_34_.png"></p>
<p><img src="https://example.com/today.png" data-filename="1_37_.png"></p>
<p><img src="https://example.com/Pre_Market_Movers.png" data-filename="Pre Market Movers.png"></p>
<p><img src="https://example.com/Daily_Sheet.png" data-filename="Daily Sheet.png"></p>
""".strip()

    assert ripster_sheet_image_urls(html) == [
        "https://example.com/NEWS_PLAY_NEW_TEMPLATE.png",
        "https://example.com/1_34_.png",
        "https://example.com/today.png",
    ]


def test_extract_tickers_from_ocr_text_keeps_standalone_symbols_and_corrections():
    text = """
Header
08-13-2026
NBIS
Long over PMH or 5/12 curl
FSLRR
LODA
TSMR
Support
Pivot
V - MA
GO
"""

    assert extract_tickers_from_ocr_text(text) == [
        "NBIS",
        "FSLR",
        "LQDA",
        "TSM",
        "V",
        "MA",
        "GO",
    ]


def test_extract_tickers_from_ocr_text_handles_leading_sheet_symbol_block():
    text = """
TENET
TRADEGROUP
SKHY
NBIS
SMCI
IREN
CRWV
BE
MRVL
NOW
ADBE
NET
DDOG
KVYO
WIX
CSCO
COHR
Support
Pivot
168.5/167.5
Rip's Day2 Day3 Play
08-14-2026
Resistance
Pivot
Action Plan
"""

    assert extract_tickers_from_ocr_text(text) == [
        "SKHY",
        "NBIS",
        "SMCI",
        "IREN",
        "CRWV",
        "BE",
        "MRVL",
        "NOW",
        "ADBE",
        "NET",
        "DDOG",
        "KVYO",
        "WIX",
        "CSCO",
        "COHR",
    ]


def test_extract_tickers_from_ocr_text_merges_symbol_block_split_by_date():
    text = """
TENET
TRADE GROUP
Support
Pivot
RDDT
CRCL
MSTR
HOOD
152/151.5
81.2/80
112/110
98.5/97.9
08-20-2026
COIN
LLY
DELL
TEMR
AEHR
HIMS
Resistance
Pivot
153/153.5
83/84
Rip's Day2 Day3 Play
Game Plan - Notes
"""

    assert extract_tickers_from_ocr_text(text) == [
        "RDDT",
        "CRCL",
        "MSTR",
        "HOOD",
        "COIN",
        "LLY",
        "DELL",
        "TEM",
        "AEHR",
        "HIMS",
    ]


def test_extract_tickers_from_ocr_text_skips_short_noisy_header_block():
    text = """
NEW
EARNINGS
MA
IRKET
PLAY
TOP
FO
CUS
TENET
TRADE GROUP
Rip's News Play
Resistance
M
Pivot
1182/1184
08-17-2026
LLY
AVGO
SPCX
HIVE
News
Top Day2 Watch
TENET
TRADEGROUP
Support
Pivot
AAOI
151.6/149.35
Rip's Day2 Day3 Play
08-17-2026
MRVL
NBIS
IREN
""".strip()

    symbols = extract_tickers_from_ocr_text(text)

    assert "MA" not in symbols
    assert "IRKET" not in symbols
    assert symbols[:5] == ["LLY", "AVGO", "SPCX", "HIVE", "AAOI"]
    assert symbols[-3:] == ["MRVL", "NBIS", "IREN"]


def test_ripster_symbols_can_come_from_ocr_when_current_html_is_image_only(
    tmp_path,
    monkeypatch,
):
    source_dir = tmp_path / "ripster_html"
    source_dir.mkdir()
    (source_dir / "08-12-2026.html").write_text(
        """
<p><a href="https://www.tradingview.com/watchlists/123">Tenet Trading View Watchlist August-12-2026</a></p>
<p><img src="https://example.com/news.png" data-filename="NEWS_PLAY_NEW_TEMPLATE.png"></p>
<p><img src="https://example.com/day2day3.png" data-filename="1_34_.png"></p>
""".strip()
    )
    monkeypatch.setattr(
        config,
        "extract_tickers_from_ripster_sheet_images",
        lambda text, cache_dir="results/ripster_ticker_ocr": ["NBIS", "LITE"],
    )

    assert html_tickers_from_dir(
        str(source_dir),
        date_patterns=["2026-08-12", "08-12-2026"],
    ) == ["NBIS", "LITE"]


def test_ripster_symbols_can_come_from_current_date_local_png(
    tmp_path,
    monkeypatch,
):
    source_dir = tmp_path / "ripster_html"
    source_dir.mkdir()
    current_image = source_dir / "Pre Market planning 08-18-2026.png"
    old_image = source_dir / "Pre Market planning 08-17-2026.png"
    current_image.write_bytes(b"fake png bytes")
    old_image.write_bytes(b"old fake png bytes")

    seen_paths = []

    def fake_ocr(paths):
        seen_paths.extend(path.name for path in paths)
        return "TENET\nTRADEGROUP\nCBRS\nSPCX\nAAOI\nSupport\nPivot"

    monkeypatch.setattr(config, "ocr_image_paths", fake_ocr)

    assert local_image_tickers_from_dir(
        str(source_dir),
        date_patterns=["2026-08-18", "08-18-2026"],
    ) == ["CBRS", "SPCX", "AAOI"]
    assert seen_paths == [current_image.name]


def test_ripster_security_requires_alert_only_mode(monkeypatch):
    monkeypatch.setattr(Config, "MODE", "ROBINHOOD_AGENTIC")
    monkeypatch.setattr(Config, "BROKER", "ROBINHOOD")
    monkeypatch.setattr(Config, "ROBINHOOD_MARKET_HOURS", "regular_hours")
    monkeypatch.setattr(Config, "RIPSTER_ORDER_MODE", "ENABLED")

    with pytest.raises(RuntimeError, match="alert-only"):
        Config.validate_ripster_alert_security()


def test_ripster_timeframe_is_independent_from_most_symbol_settings(monkeypatch):
    monkeypatch.setattr(Config, "RIPSTER_TIMEFRAME", "10Min")
    monkeypatch.setattr(
        Config,
        "SYMBOL_SETTINGS",
        {"SOXL": {"TIMEFRAME": "5Min"}},
    )

    assert Config.ripster_timeframe_for_symbol("SOXL") == "10Min"


def test_ripster_market_hours_can_differ_from_global_robinhood_setting(monkeypatch):
    monkeypatch.setattr(Config, "ROBINHOOD_MARKET_HOURS", "all_day_hours")
    monkeypatch.setattr(Config, "RIPSTER_MARKET_HOURS", "regular_hours")
    monkeypatch.setattr(Config, "RIPSTER_DATA_MARKET_HOURS", "all_day_hours")
    now = datetime(2026, 8, 14, 10, 0, tzinfo=ZoneInfo("America/New_York"))

    assert Config.robinhood_data_bounds() == "24_5"
    assert Config.ripster_data_bounds() == "24_5"
    assert Config.session_data_start_for_day(now) == "00:00"
    assert Config.session_data_start_for_day(now, Config.RIPSTER_MARKET_HOURS) == "09:30"
    assert (
        Config.session_data_start_for_day(now, Config.RIPSTER_DATA_MARKET_HOURS)
        == "00:00"
    )
