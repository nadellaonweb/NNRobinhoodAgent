from datetime import datetime, timezone

import pandas as pd

from data.data_fetcher import DataFetcher


class FakeMcpClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        return self.response


def test_robinhood_data_fetcher_normalizes_historical_bars(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    fetcher = DataFetcher.__new__(DataFetcher)
    fetcher.source = "ROBINHOOD"
    fetcher.client = FakeMcpClient({
        "results": [
            {
                "symbol": "SOXL",
                "historicals": [
                    {
                        "begins_at": "2026-06-01T13:30:00Z",
                        "open_price": "10",
                        "high_price": "11",
                        "low_price": "9",
                        "close_price": "10.5",
                        "volume": "1000",
                    }
                ],
            }
        ]
    })

    df = fetcher._fetch_robinhood_bars(
        "SOXL",
        datetime(2026, 6, 1, 13, 30, tzinfo=timezone.utc),
        datetime(2026, 6, 1, 14, 0, tzinfo=timezone.utc),
        "5Min",
    )

    assert list(df.columns) == ["time", "open", "high", "low", "close", "volume"]
    assert df.iloc[0]["time"] == pd.Timestamp("2026-06-01T13:30:00Z")
    assert df.iloc[0]["close"] == 10.5
    assert fetcher.client.calls[0][0] == "get_equity_historicals"
    assert fetcher.client.calls[0][1]["interval"] == "5minute"
    assert fetcher.client.calls[0][1]["bounds"] == "regular"


def test_robinhood_data_fetcher_uses_session_data_bounds(monkeypatch):
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")
    fetcher = DataFetcher.__new__(DataFetcher)
    fetcher.source = "ROBINHOOD"
    fetcher.client = FakeMcpClient({
        "historicals": [
            {
                "begins_at": "2026-06-01T13:30:00Z",
                "open": "10",
                "high": "11",
                "low": "9",
                "close": "10.5",
                "volume": "1000",
            }
        ]
    })

    fetcher._fetch_robinhood_bars(
        "SOXL",
        datetime(2026, 6, 1, 13, 30, tzinfo=timezone.utc),
        datetime(2026, 6, 1, 14, 0, tzinfo=timezone.utc),
        "5Min",
    )

    assert fetcher.client.calls[0][1]["bounds"] == "24_5"


def test_robinhood_data_fetcher_empty_response_has_bar_columns():
    fetcher = DataFetcher.__new__(DataFetcher)
    fetcher.source = "ROBINHOOD"
    fetcher.client = FakeMcpClient({"results": []})

    df = fetcher._fetch_robinhood_bars(
        "QQQ",
        datetime(2026, 7, 5, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 7, 5, 1, 0, tzinfo=timezone.utc),
        "5Min",
    )

    assert df.empty
    assert list(df.columns) == ["time", "open", "high", "low", "close", "volume"]


def test_robinhood_data_fetcher_chunks_long_regular_intraday_windows(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    fetcher = DataFetcher.__new__(DataFetcher)
    fetcher.source = "ROBINHOOD"
    fetcher.client = FakeMcpClient({
        "historicals": [
            {
                "begins_at": "2026-06-01T13:30:00Z",
                "open": "10",
                "high": "11",
                "low": "9",
                "close": "10.5",
                "volume": "1000",
            }
        ]
    })

    df = fetcher.fetch_bars(
        "SOXL",
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end=datetime(2026, 7, 1, tzinfo=timezone.utc),
        timeframe="5Min",
    )

    assert len(fetcher.client.calls) == 4
    assert len(df) == 1
    assert list(df.columns) == ["time", "open", "high", "low", "close", "volume"]


def test_robinhood_data_fetcher_chunks_all_day_windows_at_shorter_limit(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")
    fetcher = DataFetcher.__new__(DataFetcher)
    fetcher.source = "ROBINHOOD"
    fetcher.client = FakeMcpClient({
        "historicals": [
            {
                "begins_at": "2026-06-01T13:30:00Z",
                "open": "10",
                "high": "11",
                "low": "9",
                "close": "10.5",
                "volume": "1000",
            }
        ]
    })

    fetcher.fetch_bars(
        "SOXL",
        start=datetime(2026, 6, 1, tzinfo=timezone.utc),
        end=datetime(2026, 7, 1, tzinfo=timezone.utc),
        timeframe="5Min",
    )

    assert len(fetcher.client.calls) == 3


def test_robinhood_data_fetcher_accepts_bounds_override(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")
    fetcher = DataFetcher.__new__(DataFetcher)
    fetcher.source = "ROBINHOOD"
    fetcher.client = FakeMcpClient({"historicals": []})

    fetcher.fetch_bars(
        "SOXL",
        start=datetime(2026, 6, 1, tzinfo=timezone.utc),
        end=datetime(2026, 6, 2, tzinfo=timezone.utc),
        timeframe="5Min",
        bounds="regular",
    )

    assert fetcher.client.calls[0][1]["bounds"] == "regular"


def test_robinhood_data_fetcher_resamples_15_minute_bars():
    rows = [
        {
            "begins_at": "2026-06-01T13:30:00Z",
            "open": "10",
            "high": "11",
            "low": "9",
            "close": "10.5",
            "volume": "100",
        },
        {
            "begins_at": "2026-06-01T13:35:00Z",
            "open": "10.5",
            "high": "12",
            "low": "10",
            "close": "11.5",
            "volume": "200",
        },
        {
            "begins_at": "2026-06-01T13:40:00Z",
            "open": "11.5",
            "high": "13",
            "low": "11",
            "close": "12.5",
            "volume": "300",
        },
    ]
    fetcher = DataFetcher.__new__(DataFetcher)
    fetcher.source = "ROBINHOOD"
    fetcher.client = FakeMcpClient({"historicals": rows})

    df = fetcher._fetch_robinhood_bars(
        "SOXL",
        datetime(2026, 6, 1, 13, 30, tzinfo=timezone.utc),
        datetime(2026, 6, 1, 13, 45, tzinfo=timezone.utc),
        "15Min",
    )

    assert len(df) == 1
    assert df.iloc[0]["open"] == 10
    assert df.iloc[0]["high"] == 13
    assert df.iloc[0]["low"] == 9
    assert df.iloc[0]["close"] == 12.5
    assert df.iloc[0]["volume"] == 600
