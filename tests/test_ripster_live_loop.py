from datetime import datetime
from zoneinfo import ZoneInfo

import live_loop_ripster_ema_cloud_alerts as ripster_loop


class CapturingStatusAlerts:
    def __init__(self):
        self.statuses = []

    def agent_status(self, status: str, detail: str = ""):
        self.statuses.append((status, detail))


def test_ripster_source_gate_waits_without_alert_before_30_minutes(monkeypatch):
    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_symbols",
        classmethod(lambda cls, now=None: []),
    )
    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_files",
        classmethod(lambda cls, now=None: []),
    )
    fake_alerts = CapturingStatusAlerts()
    monkeypatch.setattr(ripster_loop, "alerts", fake_alerts)
    now = datetime(2026, 8, 19, 9, 55, tzinfo=ZoneInfo("America/New_York"))
    state = {}

    assert ripster_loop.ensure_ripster_source_ready(now, state) is False
    assert state == {}
    assert fake_alerts.statuses == []


def test_ripster_source_gate_sends_warning_after_30_minutes(monkeypatch):
    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_symbols",
        classmethod(lambda cls, now=None: []),
    )
    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_files",
        classmethod(lambda cls, now=None: []),
    )
    fake_alerts = CapturingStatusAlerts()
    monkeypatch.setattr(ripster_loop, "alerts", fake_alerts)
    now = datetime(2026, 8, 19, 10, 0, tzinfo=ZoneInfo("America/New_York"))
    state = {}

    assert ripster_loop.ensure_ripster_source_ready(now, state) is False
    assert state["warning_source_date"] == "2026-08-19"
    assert fake_alerts.statuses[0][0] == "RIPSTER_SOURCE_FILE_MISSING_30M"
    assert "timestamp=2026-08-19 10:00:00 EDT" in fake_alerts.statuses[0][1]


def test_ripster_source_gate_sends_final_after_60_minutes(monkeypatch):
    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_symbols",
        classmethod(lambda cls, now=None: []),
    )
    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_files",
        classmethod(lambda cls, now=None: []),
    )
    fake_alerts = CapturingStatusAlerts()
    monkeypatch.setattr(ripster_loop, "alerts", fake_alerts)
    now = datetime(2026, 8, 19, 10, 30, tzinfo=ZoneInfo("America/New_York"))
    state = {"warning_source_date": "2026-08-19"}

    assert ripster_loop.ensure_ripster_source_ready(now, state) is False
    assert state["abandoned_source_date"] == "2026-08-19"
    assert state["final_source_date"] == "2026-08-19"
    assert fake_alerts.statuses[0][0] == "RIPSTER_SOURCE_FILE_NOT_FOUND_FINAL"
    assert "timestamp=2026-08-19 10:30:00 EDT" in fake_alerts.statuses[0][1]


def test_ripster_source_gate_marks_day_processed_when_source_has_symbols(monkeypatch):
    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_symbols",
        classmethod(lambda cls, now=None: ["WYFI", "DUOL"]),
    )
    now = datetime(2026, 8, 19, 9, 30, tzinfo=ZoneInfo("America/New_York"))
    state = {}

    assert ripster_loop.ensure_ripster_source_ready(now, state) is True
    assert state["processed_source_date"] == "2026-08-19"


def test_ripster_source_gate_does_not_recheck_after_day_is_processed(monkeypatch):
    def fail_if_called(cls, now=None):
        raise AssertionError("source should not be rechecked after processing")

    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_symbols",
        classmethod(fail_if_called),
    )
    now = datetime(2026, 8, 19, 9, 35, tzinfo=ZoneInfo("America/New_York"))

    assert ripster_loop.ensure_ripster_source_ready(
        now,
        {"processed_source_date": "2026-08-19"},
    )


def test_ripster_source_gate_does_not_recheck_after_day_is_abandoned(monkeypatch):
    def fail_if_called(cls, now=None):
        raise AssertionError("source should not be rechecked after abandonment")

    monkeypatch.setattr(
        ripster_loop.Config,
        "ripster_source_symbols",
        classmethod(fail_if_called),
    )
    now = datetime(2026, 8, 19, 10, 35, tzinfo=ZoneInfo("America/New_York"))

    assert not ripster_loop.ensure_ripster_source_ready(
        now,
        {"abandoned_source_date": "2026-08-19"},
    )
