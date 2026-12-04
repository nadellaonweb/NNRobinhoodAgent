import pandas as pd

import run_ripster_ema_cloud_alerts
from strategy.ripster_ema_cloud_strategy import RipsterEmaCloudStrategy


def sample_df(closes):
    return pd.DataFrame(
        {
            "time": pd.date_range(
                "2026-08-12 13:30",
                periods=len(closes),
                freq="10min",
                tz="UTC",
            ),
            "open": closes,
            "high": [value + 1 for value in closes],
            "low": [value - 1 for value in closes],
            "close": closes,
            "volume": [1000] * len(closes),
        }
    )


class FakeFetcher:
    def __init__(self, df):
        self.df = df
        self.calls = []

    def fetch_bars(self, symbol, days, timeframe, bounds=None):
        self.calls.append({
            "symbol": symbol,
            "days": days,
            "timeframe": timeframe,
            "bounds": bounds,
        })
        return self.df.copy()


class CapturingAlerts:
    def __init__(self):
        self.alerts = []

    def ripster_long_position_alert(self, **kwargs):
        self.alerts.append(kwargs)

    def ripster_short_position_alert(self, **kwargs):
        self.alerts.append(kwargs)


def test_ripster_alert_opens_long_once_for_cloud2_buy_above_cloud3(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")

    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 2": (1, 2),
            "EMA Cloud 3": (2, 10),
        },
    )
    fetcher = FakeFetcher(sample_df([10.0] * 10 + [8.0, 12.0]))
    alerts = CapturingAlerts()
    state = run_ripster_ema_cloud_alerts.load_state()

    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)
    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)

    assert len(alerts.alerts) == 1
    assert alerts.alerts[0]["symbol"] == "SOXL"
    assert alerts.alerts[0]["side"] == "BUY"
    assert alerts.alerts[0]["condition"] == "MA Cloud 2 BUY above EMA Cloud 3"
    assert state["long_positions"]["SOXL"]["entry_price"] == 12.0


def test_ripster_alert_fetches_all_day_data_when_alert_window_is_regular(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")
    monkeypatch.setattr("core.config.Config.RIPSTER_MARKET_HOURS", "regular_hours")
    monkeypatch.setattr("core.config.Config.RIPSTER_DATA_MARKET_HOURS", "all_day_hours")

    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 2": (1, 2),
            "EMA Cloud 3": (2, 10),
        },
    )
    fetcher = FakeFetcher(sample_df([10.0] * 10 + [8.0, 12.0]))
    alerts = CapturingAlerts()
    state = run_ripster_ema_cloud_alerts.load_state()

    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)

    assert fetcher.calls[0]["bounds"] == "24_5"


def test_ripster_signal_row_can_report_without_sending_or_saving(
    tmp_path,
    monkeypatch,
):
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", state_path)
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")

    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 2": (1, 2),
            "EMA Cloud 3": (2, 10),
        },
    )
    latest = strategy.generate_signals(sample_df([10.0] * 10 + [8.0, 12.0])).iloc[-1]
    alerts = CapturingAlerts()
    state = {"sent": [], "long_positions": {}, "short_positions": {}}

    alert_type = run_ripster_ema_cloud_alerts.process_signal_row(
        "SOXL",
        latest,
        alerts,
        state,
        send_alerts=False,
        persist_state=False,
    )

    assert alert_type == "LONG_OPEN"
    assert alerts.alerts == []
    assert state["long_positions"]["SOXL"]["entry_price"] == 12.0
    assert len(state["sent"]) == 1
    assert not state_path.exists()


def test_ripster_alert_ignores_cloud2_buy_below_cloud3(tmp_path, monkeypatch):
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")

    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 2": (1, 2),
            "EMA Cloud 3": (2, 10),
        },
    )
    fetcher = FakeFetcher(sample_df([100.0] * 9 + [10.0, 8.0, 12.0]))
    alerts = CapturingAlerts()
    state = run_ripster_ema_cloud_alerts.load_state()

    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)

    assert alerts.alerts == []
    assert state["long_positions"] == {}


def test_ripster_alert_closes_open_long_on_cloud2_sell(tmp_path, monkeypatch):
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")

    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 2": (1, 2),
            "EMA Cloud 3": (2, 3),
        },
    )
    fetcher = FakeFetcher(sample_df([10.0] * 10 + [12.0, 8.0]))
    alerts = CapturingAlerts()
    state = {
        "sent": [],
        "long_positions": {
            "SOXL": {
                "entry_price": 12.0,
                "entry_time": "TEST",
                "cloud": "EMA Cloud 2",
            },
        },
    }

    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)

    assert len(alerts.alerts) == 1
    assert alerts.alerts[0]["side"] == "SELL"
    assert alerts.alerts[0]["condition"] == "EMA Cloud 2 SELL"
    assert state["long_positions"] == {}


def test_ripster_alert_opens_short_once_for_cloud2_sell_below_cloud3(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")

    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 2": (1, 2),
            "EMA Cloud 3": (2, 10),
        },
    )
    fetcher = FakeFetcher(sample_df([10.0] * 10 + [12.0, 8.0]))
    alerts = CapturingAlerts()
    state = run_ripster_ema_cloud_alerts.load_state()

    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)
    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)

    assert len(alerts.alerts) == 1
    assert alerts.alerts[0]["symbol"] == "SOXL"
    assert alerts.alerts[0]["side"] == "SELL"
    assert alerts.alerts[0]["condition"] == "MA Cloud 2 SELL below EMA Cloud 3"
    assert state["short_positions"]["SOXL"]["entry_price"] == 8.0


def test_ripster_alert_closes_open_short_on_cloud2_buy_below_cloud3(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")

    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 2": (1, 2),
            "EMA Cloud 3": (10, 10),
        },
    )
    fetcher = FakeFetcher(sample_df([100.0] * 10 + [10.0, 8.0, 12.0]))
    alerts = CapturingAlerts()
    state = {
        "sent": [],
        "long_positions": {},
        "short_positions": {
            "SOXL": {
                "entry_price": 8.0,
                "entry_time": "TEST",
                "cloud": "EMA Cloud 2",
            },
        },
    }

    run_ripster_ema_cloud_alerts.process_symbol("SOXL", fetcher, strategy, alerts, state)

    assert len(alerts.alerts) == 1
    assert alerts.alerts[0]["side"] == "BUY"
    assert alerts.alerts[0]["condition"] == "EMA Cloud 2 BUY"
    assert state["short_positions"] == {}


def test_ripster_alert_closes_open_short_on_cloud2_buy_above_cloud3(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(run_ripster_ema_cloud_alerts, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr("core.config.Config.RIPSTER_SIGNAL_CLOUD", "EMA Cloud 2")

    latest = pd.Series(
        {
            "time": pd.Timestamp("2026-08-13 14:50", tz="UTC"),
            "time_et": "2026-08-13 10:50:00-04:00",
            "signal": "BUY",
            "close": 30.91,
            "signal_short_ma": 30.86,
            "signal_long_ma": 30.85,
            "ema_cloud_3_short_ma": 30.20,
            "ema_cloud_3_long_ma": 30.50,
        }
    )
    alerts = CapturingAlerts()
    state = {
        "sent": [],
        "long_positions": {},
        "short_positions": {
            "FIGR": {
                "entry_price": 30.21,
                "entry_time": "2026-08-13 10:30:00-04:00",
                "cloud": "EMA Cloud 2",
            },
        },
    }

    alert_type = run_ripster_ema_cloud_alerts.process_signal_row(
        "FIGR",
        latest,
        alerts,
        state,
    )

    assert alert_type == "SHORT_CLOSE"
    assert len(alerts.alerts) == 1
    assert alerts.alerts[0]["side"] == "BUY"
    assert alerts.alerts[0]["condition"] == "EMA Cloud 2 BUY"
    assert state["short_positions"] == {}


def test_confirmed_signals_keeps_only_closed_candles(monkeypatch):
    monkeypatch.setattr("core.config.Config.RIPSTER_CONFIRM_ON_CLOSE", True)
    now = pd.Timestamp.now(tz="UTC")
    signals = pd.DataFrame(
        {
            "time": [
                now - pd.Timedelta(minutes=20),
                now - pd.Timedelta(minutes=5),
            ],
            "signal": ["BUY", "SELL"],
        }
    )

    result = run_ripster_ema_cloud_alerts.confirmed_signals(signals, "10Min")

    assert result["signal"].tolist() == ["BUY"]


def test_confirmed_signals_can_allow_current_candle(monkeypatch):
    monkeypatch.setattr("core.config.Config.RIPSTER_CONFIRM_ON_CLOSE", False)
    now = pd.Timestamp.now(tz="UTC")
    signals = pd.DataFrame(
        {
            "time": [
                now - pd.Timedelta(minutes=20),
                now - pd.Timedelta(minutes=5),
            ],
            "signal": ["BUY", "SELL"],
        }
    )

    result = run_ripster_ema_cloud_alerts.confirmed_signals(signals, "10Min")

    assert result["signal"].tolist() == ["BUY", "SELL"]
