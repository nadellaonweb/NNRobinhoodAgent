import pandas as pd

from agent.most_live_agent import MostLiveAgent
from agent.most_only_agent import MostOnlyAgent
from strategy.regime_filter import RegimeFilter


class FakePosition:
    def __init__(
        self,
        qty=0,
        avg_entry_price=100.0,
        market_value=0.0,
        cost_basis=0.0,
        unrealized_pl=0.0,
    ):
        self.qty = qty
        self.avg_entry_price = avg_entry_price
        self.market_value = market_value
        self.cost_basis = cost_basis
        self.unrealized_pl = unrealized_pl


class FakeOrder:
    def __init__(self, filled_qty=0, filled_avg_price=None, status="filled"):
        self.id = "fake-order-id"
        self.filled_qty = filled_qty
        self.filled_avg_price = filled_avg_price
        self.status = status


class FakeBroker:
    def __init__(
        self,
        qty=0,
        avg_entry=100.0,
        sell_order=None,
        buy_order=None,
        filled_qty=0,
        equity=30000.0,
        buying_power=30000.0,
        events=None,
        positions=None,
        orders_enabled=True,
        pending_sell_qty=0,
    ):
        self.qty = qty
        self.avg_entry = avg_entry
        self.sell_order = sell_order
        self.buy_order = buy_order
        self.filled_qty = filled_qty
        self.equity = equity
        self.buying_power = buying_power
        self.events = events if events is not None else []
        self.positions = positions or {}
        self._orders_enabled = orders_enabled
        self.pending_sell_qty = pending_sell_qty
        self.buy_calls = []
        self.sell_calls = []

    def orders_enabled(self):
        return self._orders_enabled

    def get_position(self, symbol):
        return self.positions.get(symbol)

    def get_position_qty(self, symbol):
        position = self.get_position(symbol)
        if position is not None:
            return int(float(position.qty))
        return self.qty

    def get_position_avg_entry_price(self, symbol):
        position = self.get_position(symbol)
        if position is not None:
            return float(position.avg_entry_price)
        return self.avg_entry

    def get_position_pending_sell_qty(self, symbol):
        return self.pending_sell_qty

    def get_equity(self):
        return self.equity

    def get_buying_power(self):
        return self.buying_power

    def get_cash(self):
        return self.buying_power

    def sell_market(self, symbol, shares):
        self.sell_calls.append((symbol, shares))
        return self.sell_order

    def buy_market(self, symbol, shares):
        self.events.append("broker.buy_market")
        self.buy_calls.append((symbol, shares))
        return self.buy_order

    def wait_for_position(self, symbol, min_qty=1, timeout_seconds=20):
        return self.filled_qty

    def wait_for_order_fill(self, order, timeout_seconds=30):
        return order


class FakeAlerts:
    def __init__(self, events=None):
        self.events = events if events is not None else []
        self.statuses = []
        self.exits = []
        self.entries = []
        self.daily_reports = []
        self.weekly_reports = []

    def agent_status(self, status, message):
        self.statuses.append((status, message))

    def trade_exit(self, **kwargs):
        self.exits.append(kwargs)

    def trade_entry(self, **kwargs):
        self.events.append("alerts.trade_entry")
        self.entries.append(kwargs)

    def most_daily_report(self, summary):
        self.daily_reports.append(summary)

    def most_weekly_report(self, summary):
        self.weekly_reports.append(summary)


class FakeLogger:
    def __init__(self):
        self.infos = []
        self.warnings = []

    def info(self, message):
        self.infos.append(message)

    def warning(self, message):
        self.warnings.append(message)


def make_agent(tmp_path, broker, events=None):
    agent = MostLiveAgent.__new__(MostLiveAgent)
    agent.broker = broker
    agent.alerts = FakeAlerts(events)
    agent.state_file = tmp_path / "most_paper_state.json"
    agent.positions = {}
    agent.daily_trades = []
    agent.entry_counts = {}
    agent.entry_alerts = {}
    agent.report_sent_days = []
    agent.report_sent_weeks = []
    return agent


def make_row(**overrides):
    row = {
        "time": pd.Timestamp("2026-05-14 14:00", tz="UTC"),
        "time_et": pd.Timestamp("2026-05-14 10:00", tz="America/New_York"),
        "open": 99.0,
        "high": 96.0,
        "low": 94.0,
        "close": 95.0,
        "most_trail2": 96.0,
        "signal": "HOLD",
    }
    row.update(overrides)
    return pd.Series(row)


def test_trail_stop_is_ignored_without_sell_signal(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=10, sell_order=None))
    agent.positions["SOXL"] = {"entry_price": 100.0, "setup": "MOST_CROSSOVER"}

    agent.process_symbol("SOXL", make_row(), today_regime="BULLISH")

    assert "SOXL" in agent.positions
    assert agent.alerts.exits == []
    assert agent.alerts.statuses == []


def test_broker_position_without_local_state_is_recovered(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=5, avg_entry=101.25))

    agent.process_symbol(
        "SOXL",
        make_row(low=100.0, close=103.0, most_trail2=99.0),
        today_regime="BULLISH",
    )

    assert agent.positions["SOXL"]["entry_price"] == 101.25
    assert agent.positions["SOXL"]["initial_qty"] == 5
    assert agent.state_file.exists()
    assert agent.alerts.entries == []


def test_recovered_same_day_delayed_fill_sends_entry_alert(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=5, avg_entry=101.25))
    agent.entry_counts["2026-05-14"] = 1

    agent.process_symbol(
        "SOXL",
        make_row(
            close=103.0,
            most_trail1=103.0,
            most_trail2=99.0,
            setup="MOST_ONLY_CROSSOVER",
            volume=2000,
            volume_ma=1000,
            adx=22,
        ),
        today_regime="BULLISH",
    )

    assert agent.alerts.entries == [
        {
            "symbol": "SOXL",
            "shares": 5,
            "price": 101.25,
            "stop": None,
            "time": pd.Timestamp("2026-05-14 14:00", tz="UTC"),
            "target": None,
            "target_1": None,
            "confidence": 100,
            "setup": "MOST_ONLY_CROSSOVER_RECOVERED_FILL",
            "adx": 22,
            "volume_ratio": 2.0,
        }
    ]
    assert agent.entry_alerts["2026-05-14"] == ["SOXL"]


def test_buy_signal_sends_entry_alert_before_broker_order(tmp_path):
    events = []
    broker = FakeBroker(
        qty=0,
        avg_entry=101.25,
        buy_order=object(),
        filled_qty=1,
        events=events,
    )
    agent = make_agent(tmp_path, broker, events=events)

    agent.process_symbol(
        "SOXL",
        make_row(
            close=100.0,
            most_trail1=101.0,
            most_trail2=99.0,
            signal="BUY",
            setup="MOST_ONLY_CROSSOVER",
            volume=2000,
            volume_ma=1000,
            adx=22,
        ),
        today_regime="BULLISH",
    )

    assert events[:2] == ["alerts.trade_entry", "broker.buy_market"]
    assert broker.buy_calls == [("SOXL", 1)]
    assert agent.alerts.entries[0]["price"] == 100.0
    assert agent.alerts.entries[0]["shares"] == 1
    assert agent.positions["SOXL"]["entry_price"] == 101.25
    assert agent.positions["SOXL"]["initial_qty"] == 1


def test_disabled_orders_alert_buy_signal_even_when_sizing_zero(tmp_path):
    broker = FakeBroker(
        qty=0,
        equity=5000.0,
        buying_power=0.0,
        orders_enabled=False,
    )
    agent = make_agent(tmp_path, broker)

    agent.process_symbol(
        "TSLL",
        make_row(
            close=12.60,
            most_trail1=12.44,
            most_trail2=12.19,
            signal="BUY",
            setup="MOST_ONLY_CROSSOVER",
            volume=4700,
            volume_ma=1000,
            adx=19.7,
        ),
        today_regime="BULLISH",
    )

    assert len(agent.alerts.entries) == 1
    assert agent.alerts.entries[0]["symbol"] == "TSLL"
    assert agent.alerts.entries[0]["shares"] == 1
    assert broker.buy_calls == []
    assert agent.alerts.statuses == [
        ("ALERT_ONLY", "TSLL: signal sent; broker orders are disabled")
    ]


def test_buy_signal_records_order_fill_not_early_position_snapshot(tmp_path):
    broker = FakeBroker(
        qty=0,
        avg_entry=12.13,
        buy_order=FakeOrder(filled_qty=1, filled_avg_price=12.14),
        filled_qty=1,
        equity=30000.0,
        buying_power=30000.0,
    )
    agent = make_agent(tmp_path, broker)

    agent.process_symbol(
        "TSLL",
        make_row(
            close=12.14,
            most_trail1=12.0,
            most_trail2=11.8,
            signal="BUY",
            setup="MOST_ONLY_CROSSOVER",
            volume=4700,
            volume_ma=1000,
            adx=19.7,
        ),
        today_regime="BULLISH",
    )

    assert broker.buy_calls == [("TSLL", 1)]
    assert agent.positions["TSLL"]["entry_price"] == 12.14
    assert agent.positions["TSLL"]["initial_qty"] == 1
    assert agent.daily_trades[-1]["shares"] == 1
    assert agent.daily_trades[-1]["amount"] == 12.14


def test_unfilled_buy_logs_order_status_detail(tmp_path, monkeypatch):
    fake_logger = FakeLogger()
    monkeypatch.setattr("agent.most_live_agent.logger", fake_logger)
    broker = FakeBroker(
        qty=0,
        buy_order=FakeOrder(filled_qty=0, filled_avg_price=None, status="queued"),
        filled_qty=0,
        equity=30000.0,
        buying_power=30000.0,
    )
    agent = make_agent(tmp_path, broker)

    agent.process_symbol(
        "SOXL",
        make_row(
            close=165.28,
            most_trail1=162.93,
            most_trail2=159.67,
            signal="BUY",
            setup="MOST_ONLY_CROSSOVER",
            volume=4700,
            volume_ma=1000,
        ),
        today_regime="BULLISH",
    )

    assert broker.buy_calls == [("SOXL", 1)]
    assert "SOXL" not in agent.positions
    assert any(
        "SOXL: buy submitted but not filled yet | "
        "order_id=fake-order-id | status=queued | "
        "filled_qty=0 | filled_avg_price=unknown" in message
        for message in fake_logger.warnings
    )


def test_entry_sizing_uses_fixed_order_size(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(equity=30000.0, buying_power=30000.0))

    shares = agent.calculate_entry_shares("SOXL", price=100.0)

    assert shares == 1


def test_entry_sizing_uses_capital_fraction_when_fixed_size_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_ORDER_SIZE", 0)
    agent = make_agent(tmp_path, FakeBroker(equity=30000.0, buying_power=30000.0))

    shares = agent.calculate_entry_shares("SOXL", price=100.0)

    assert shares == 75


def test_entry_sizing_uses_buying_power_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_ORDER_SIZE", 0)
    agent = make_agent(tmp_path, FakeBroker(equity=30000.0, buying_power=5000.0))

    shares = agent.calculate_entry_shares("SOXL", price=100.0)

    assert shares == 50


def test_entry_sizing_uses_max_position_value(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_ORDER_SIZE", 0)
    monkeypatch.setattr("core.config.Config.MOST_LIVE_CAPITAL_CAP", 2000)
    monkeypatch.setattr("core.config.Config.MOST_POSITION_FRACTION", 0.50)
    monkeypatch.setattr("core.config.Config.MOST_MAX_POSITION_VALUE", 1000)
    agent = make_agent(tmp_path, FakeBroker(equity=5000.0, buying_power=5000.0))

    shares = agent.calculate_entry_shares("TECL", price=250.0)

    assert shares == 4


def test_entry_sizing_respects_remaining_total_cap(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_ORDER_SIZE", 0)
    monkeypatch.setattr("core.config.Config.MOST_LIVE_CAPITAL_CAP", 2000)
    monkeypatch.setattr("core.config.Config.MOST_POSITION_FRACTION", 0.50)
    monkeypatch.setattr("core.config.Config.MOST_MAX_POSITION_VALUE", 1000)
    agent = make_agent(tmp_path, FakeBroker(equity=5000.0, buying_power=5000.0))
    agent.positions["TECL"] = {
        "entry_price": 250.0,
        "initial_qty": 6,
    }

    shares = agent.calculate_entry_shares("SOXL", price=100.0)

    assert shares == 5


def test_sell_signal_exits_open_position(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=10, sell_order=object()))
    agent.positions["SOXL"] = {"entry_price": 100.0, "setup": "MOST_CROSSOVER"}

    agent.process_symbol(
        "SOXL",
        make_row(
            open=101.0,
            high=101.0,
            low=100.5,
            close=101.0,
            most_trail2=95.0,
            signal="SELL",
            reason="MOST Trail1 crossed below Trail2",
        ),
        today_regime="BULLISH",
    )

    assert agent.broker.sell_calls == [("SOXL", 10)]
    assert "SOXL" not in agent.positions
    assert agent.alerts.exits[0]["reason"] == "MOST Trail1 crossed below Trail2"


def test_most_bearish_state_exits_open_position_without_fresh_sell_signal(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=10, sell_order=object()))
    agent.positions["SOXL"] = {"entry_price": 100.0, "setup": "MOST_CROSSOVER"}

    agent.process_symbol(
        "SOXL",
        make_row(
            close=94.0,
            most_trail1=94.0,
            most_trail2=96.0,
            signal="HOLD",
        ),
        today_regime="BULLISH",
    )

    assert agent.broker.sell_calls == [("SOXL", 10)]
    assert "SOXL" not in agent.positions
    assert agent.alerts.exits[0]["reason"] == "MOST recovery exit: Trail1 below Trail2"


def test_most_bearish_state_waits_when_robinhood_sell_is_already_pending(tmp_path):
    broker = FakeBroker(qty=1, sell_order=None, pending_sell_qty=1)
    agent = make_agent(tmp_path, broker)
    agent.positions["NVDL"] = {"entry_price": 32.07, "setup": "MOST_CROSSOVER"}

    agent.process_symbol(
        "NVDL",
        make_row(
            close=29.14,
            most_trail1=29.33,
            most_trail2=29.92,
            signal="HOLD",
        ),
        today_regime="BULLISH",
    )

    assert broker.sell_calls == []
    assert "NVDL" in agent.positions
    assert agent.positions["NVDL"]["pending_exit_alert_sent"] is True
    assert agent.alerts.exits == []
    assert agent.alerts.statuses == [
        (
            "PENDING_EXIT",
            "NVDL: exit already pending at Robinhood; 1 share(s) held for sell",
        )
    ]


def test_daily_report_totals_buy_investment_profit_and_loss(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=0))
    trade_day = pd.Timestamp("2026-05-14", tz="America/New_York").date()

    agent.record_trade(
        symbol="SOXL",
        side="BUY",
        shares=10,
        price=100.0,
        reason="ENTRY",
        time=pd.Timestamp("2026-05-14 14:00", tz="UTC"),
        trade_day=trade_day,
    )
    agent.record_trade(
        symbol="SOXL",
        side="SELL",
        shares=10,
        price=105.0,
        reason="EXIT",
        time=pd.Timestamp("2026-05-14 15:00", tz="UTC"),
        pnl=50.0,
        trade_day=trade_day,
    )
    agent.record_trade(
        symbol="TECL",
        side="SELL",
        shares=5,
        price=98.0,
        reason="EXIT",
        time=pd.Timestamp("2026-05-14 16:00", tz="UTC"),
        pnl=-20.0,
        trade_day=trade_day,
    )

    summary = agent.build_daily_report(trade_day)

    assert summary["total_trades"] == 3
    assert summary["buy_trades"] == 1
    assert summary["sell_trades"] == 2
    assert summary["total_investment"] == 1000.0
    assert summary["total_profit"] == 50.0
    assert summary["total_loss"] == 20.0
    assert summary["realized_pnl"] == 30.0


def test_daily_report_includes_open_position_details(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_SYMBOLS", ["TECL"])
    broker = FakeBroker(
        positions={
            "TECL": FakePosition(
                qty=30,
                avg_entry_price=267.73,
                market_value=8212.5,
                cost_basis=8031.9,
                unrealized_pl=-125.45,
            )
        }
    )
    agent = make_agent(tmp_path, broker)

    summary = agent.build_daily_report(
        pd.Timestamp("2026-05-14", tz="America/New_York").date()
    )

    assert summary["positions"] == [
        {
            "symbol": "TECL",
            "qty": 30,
            "avg_entry": 267.73,
            "current_price": 273.75,
            "cost_basis": 8031.9,
            "total_pl": -125.45,
        }
    ]


def test_send_daily_report_only_once_per_day(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=0))
    trade_day = pd.Timestamp("2026-05-14", tz="America/New_York").date()

    first_sent = agent.send_daily_report(trade_day)
    second_sent = agent.send_daily_report(trade_day)

    assert first_sent is True
    assert second_sent is False
    assert len(agent.alerts.daily_reports) == 1
    assert agent.report_sent_days == ["2026-05-14"]


def test_weekly_report_totals_trade_pnl_by_symbol(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=0))
    monday = pd.Timestamp("2026-05-11", tz="America/New_York").date()
    tuesday = pd.Timestamp("2026-05-12", tz="America/New_York").date()
    friday = pd.Timestamp("2026-05-15", tz="America/New_York").date()
    next_monday = pd.Timestamp("2026-05-18", tz="America/New_York").date()

    agent.record_trade(
        symbol="SOXL",
        side="BUY",
        shares=10,
        price=100.0,
        reason="ENTRY",
        time=pd.Timestamp("2026-05-11 14:00", tz="UTC"),
        trade_day=monday,
    )
    agent.record_trade(
        symbol="SOXL",
        side="SELL",
        shares=10,
        price=106.0,
        reason="EXIT",
        time=pd.Timestamp("2026-05-12 15:00", tz="UTC"),
        pnl=60.0,
        trade_day=tuesday,
    )
    agent.record_trade(
        symbol="TECL",
        side="BUY",
        shares=5,
        price=200.0,
        reason="ENTRY",
        time=pd.Timestamp("2026-05-15 14:00", tz="UTC"),
        trade_day=friday,
    )
    agent.record_trade(
        symbol="TECL",
        side="SELL",
        shares=5,
        price=196.0,
        reason="EXIT",
        time=pd.Timestamp("2026-05-15 15:00", tz="UTC"),
        pnl=-20.0,
        trade_day=friday,
    )
    agent.record_trade(
        symbol="TNA",
        side="SELL",
        shares=1,
        price=50.0,
        reason="NEXT_WEEK",
        time=pd.Timestamp("2026-05-18 15:00", tz="UTC"),
        pnl=99.0,
        trade_day=next_monday,
    )

    summary = agent.build_weekly_report(friday)

    assert summary["week_start"] == "2026-05-11"
    assert summary["week_end"] == "2026-05-15"
    assert summary["total_trades"] == 4
    assert summary["buy_trades"] == 2
    assert summary["sell_trades"] == 2
    assert summary["wins"] == 1
    assert summary["losses"] == 1
    assert summary["total_investment"] == 2000.0
    assert summary["total_profit"] == 60.0
    assert summary["total_loss"] == 20.0
    assert summary["realized_pnl"] == 40.0
    assert summary["symbols"] == [
        {
            "symbol": "SOXL",
            "buys": 1,
            "sells": 1,
            "shares_bought": 10,
            "shares_sold": 10,
            "investment": 1000.0,
            "realized_pnl": 60.0,
        },
        {
            "symbol": "TECL",
            "buys": 1,
            "sells": 1,
            "shares_bought": 5,
            "shares_sold": 5,
            "investment": 1000.0,
            "realized_pnl": -20.0,
        },
    ]


def test_send_weekly_report_only_once_per_week(tmp_path):
    agent = make_agent(tmp_path, FakeBroker(qty=0))
    friday = pd.Timestamp("2026-05-15", tz="America/New_York").date()

    first_sent = agent.send_weekly_report(friday)
    second_sent = agent.send_weekly_report(friday)

    assert first_sent is True
    assert second_sent is False
    assert len(agent.alerts.weekly_reports) == 1
    assert agent.report_sent_weeks == ["2026-05-11_2026-05-15"]


def test_base_most_live_agent_requires_bullish_regime():
    assert MostLiveAgent.required_regime == RegimeFilter.BULLISH


def test_most_only_agent_uses_symbol_only_entries():
    assert MostOnlyAgent.required_regime is None
