from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

import live_loop_most_only
import supervise_most_only
from data.market_hours import filter_regular_trading_hours


def make_bars():
    return pd.DataFrame({
        "time": pd.to_datetime(
            [
                "2026-06-01T08:00:00Z",  # 04:00 ET
                "2026-06-01T13:00:00Z",  # 09:00 ET
                "2026-06-01T13:30:00Z",  # 09:30 ET
                "2026-06-01T20:00:00Z",  # 16:00 ET
                "2026-06-01T23:59:00Z",  # 19:59 ET
                "2026-06-06T14:00:00Z",  # Saturday 10:00 ET
                "2026-06-08T00:00:00Z",  # Sunday 20:00 ET
            ],
            utc=True,
        ),
        "open": [1, 2, 3, 4, 5, 6, 7],
        "high": [1, 2, 3, 4, 5, 6, 7],
        "low": [1, 2, 3, 4, 5, 6, 7],
        "close": [1, 2, 3, 4, 5, 6, 7],
        "volume": [100, 100, 100, 100, 100, 100, 100],
    })


def test_filter_market_hours_regular(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")

    df = filter_regular_trading_hours(make_bars())

    assert list(df["close"]) == [3, 4]


def test_filter_market_hours_extended(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "extended_hours")

    df = filter_regular_trading_hours(make_bars())

    assert list(df["close"]) == [1, 2, 3, 4, 5]


def test_filter_market_hours_all_day(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")

    df = filter_regular_trading_hours(make_bars())

    assert list(df["close"]) == [1, 2, 3, 4, 5, 7]


def test_live_loop_window_uses_market_hours(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "extended_hours")
    et = ZoneInfo("America/New_York")

    assert live_loop_most_only.within_window(datetime(2026, 6, 1, 4, 0, tzinfo=et))
    assert live_loop_most_only.within_window(datetime(2026, 6, 1, 20, 4, tzinfo=et))
    assert live_loop_most_only.past_loop_stop(datetime(2026, 6, 1, 20, 5, tzinfo=et))


def test_regular_hours_still_skips_weekends(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    et = ZoneInfo("America/New_York")
    saturday = datetime(2026, 6, 6, 10, 0, tzinfo=et)

    assert live_loop_most_only.should_skip_weekend(saturday)
    assert not supervise_most_only.in_trading_window(saturday)


def test_regular_hours_live_loop_start_stop_window(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    et = ZoneInfo("America/New_York")

    assert not live_loop_most_only.within_window(
        datetime(2026, 6, 1, 8, 59, tzinfo=et)
    )
    assert live_loop_most_only.within_window(
        datetime(2026, 6, 1, 9, 0, tzinfo=et)
    )
    assert live_loop_most_only.within_window(
        datetime(2026, 6, 1, 16, 29, tzinfo=et)
    )
    assert not live_loop_most_only.within_window(
        datetime(2026, 6, 1, 16, 30, tzinfo=et)
    )
    assert live_loop_most_only.past_loop_stop(
        datetime(2026, 6, 1, 16, 30, tzinfo=et)
    )


def test_regular_hours_execution_window_excludes_buffers(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    et = ZoneInfo("America/New_York")

    assert not live_loop_most_only.within_execution_window(
        datetime(2026, 6, 1, 9, 29, tzinfo=et)
    )
    assert live_loop_most_only.within_execution_window(
        datetime(2026, 6, 1, 9, 30, tzinfo=et)
    )
    assert live_loop_most_only.within_execution_window(
        datetime(2026, 6, 1, 16, 4, tzinfo=et)
    )
    assert not live_loop_most_only.within_execution_window(
        datetime(2026, 6, 1, 16, 5, tzinfo=et)
    )


def test_regular_hours_supervisor_next_start_after_stop(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    et = ZoneInfo("America/New_York")

    assert supervise_most_only.next_trading_start(
        datetime(2026, 6, 1, 16, 31, tzinfo=et)
    ) == datetime(2026, 6, 2, 9, 0, tzinfo=et)


def test_extended_hours_skips_weekends(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "extended_hours")
    et = ZoneInfo("America/New_York")
    saturday = datetime(2026, 6, 6, 10, 0, tzinfo=et)

    assert live_loop_most_only.should_skip_weekend(saturday)
    assert not supervise_most_only.in_trading_window(saturday)


def test_all_day_hours_allows_sunday_evening_not_saturday(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")
    et = ZoneInfo("America/New_York")
    saturday = datetime(2026, 6, 6, 10, 0, tzinfo=et)
    sunday_morning = datetime(2026, 6, 7, 10, 0, tzinfo=et)
    sunday_evening = datetime(2026, 6, 7, 20, 0, tzinfo=et)

    assert live_loop_most_only.should_skip_weekend(saturday)
    assert not supervise_most_only.in_trading_window(saturday)
    assert not live_loop_most_only.within_window(sunday_morning)
    assert live_loop_most_only.within_window(sunday_evening)
    assert supervise_most_only.in_trading_window(sunday_evening)


def test_all_day_next_trading_start_from_saturday_is_sunday_evening(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")
    et = ZoneInfo("America/New_York")
    saturday = datetime(2026, 6, 6, 10, 0, tzinfo=et)

    assert supervise_most_only.next_trading_start(saturday) == datetime(
        2026,
        6,
        7,
        20,
        0,
        tzinfo=et,
    )


def test_all_day_hours_stops_friday_evening(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")
    et = ZoneInfo("America/New_York")
    friday_before_stop = datetime(2026, 6, 5, 20, 4, tzinfo=et)
    friday_after_stop = datetime(2026, 6, 5, 20, 6, tzinfo=et)

    assert live_loop_most_only.within_window(friday_before_stop)
    assert supervise_most_only.in_trading_window(friday_before_stop)
    assert not live_loop_most_only.within_window(friday_after_stop)
    assert not supervise_most_only.in_trading_window(friday_after_stop)
