import pytest
from datetime import datetime
from zoneinfo import ZoneInfo

from core.config import Config
from execution.robinhood_mcp_broker import RobinhoodMcpBroker


class FakeMcpClient:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        response = self.responses.get(name)
        if callable(response):
            return response(arguments or {})
        return response


@pytest.fixture(autouse=True)
def robinhood_config(monkeypatch):
    monkeypatch.setattr("core.config.Config.MODE", "ROBINHOOD_AGENTIC")
    monkeypatch.setattr("core.config.Config.BROKER", "ROBINHOOD")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ACCOUNT_NUMBER", "RH123")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "DISABLED")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_EXTEND_CLOSE_ORDERS", True)
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", False)


def test_robinhood_broker_reads_portfolio_values():
    client = FakeMcpClient({
        "get_portfolio": {
            "portfolio": {
                "total_equity": {"amount": "30000.50"},
                "buying_power": {"amount": "12500.25"},
            }
        }
    })
    broker = RobinhoodMcpBroker(client=client)

    assert broker.get_equity() == 30000.50
    assert broker.get_buying_power() == 12500.25
    assert client.calls == [
        ("get_portfolio", {"account_number": "RH123"}),
        ("get_portfolio", {"account_number": "RH123"}),
    ]


def test_robinhood_broker_reads_nested_buying_power_shape():
    client = FakeMcpClient({
        "get_portfolio": {
            "data": {
                "total_value": "5000",
                "cash": "4900",
                "buying_power": {
                    "buying_power": "5000.0000",
                    "unleveraged_buying_power": "5000.0000",
                    "display_currency": "USD",
                },
            }
        }
    })
    broker = RobinhoodMcpBroker(client=client)

    assert broker.get_equity() == 5000
    assert broker.get_buying_power() == 5000
    assert broker.get_cash() == 4900


def test_robinhood_broker_auto_discovers_single_account(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ACCOUNT_NUMBER", None)
    client = FakeMcpClient({
        "get_accounts": {
            "data": {
                "accounts": [
                    {"account_number": "RH123"}
                ]
            }
        },
        "get_portfolio": {
            "portfolio": {
                "cash": "1200",
            }
        },
    })
    broker = RobinhoodMcpBroker(client=client)

    assert broker.get_cash() == 1200
    assert client.calls == [
        ("get_accounts", {}),
        ("get_portfolio", {"account_number": "RH123"}),
    ]


def test_robinhood_broker_requires_explicit_account_when_multiple(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ACCOUNT_NUMBER", None)
    client = FakeMcpClient({
        "get_accounts": {
            "accounts": [
                {"account_number": "RH123"},
                {"account_number": "RH456"},
            ]
        }
    })
    broker = RobinhoodMcpBroker(client=client)

    with pytest.raises(RuntimeError, match="Multiple Robinhood accounts"):
        broker.get_cash()


def test_robinhood_broker_reads_equity_positions():
    client = FakeMcpClient({
        "get_equity_positions": {
            "positions": [
                {
                    "symbol": "SOXL",
                    "quantity": "7",
                    "average_cost": "28.50",
                    "market_value": "210.00",
                    "cost_basis": "199.50",
                    "unrealized_pl": "10.50",
                }
            ]
        }
    })
    broker = RobinhoodMcpBroker(client=client)

    position = broker.get_position("SOXL")

    assert position.qty == 7
    assert position.avg_entry_price == 28.50
    assert broker.get_position_qty("SOXL") == 7
    assert broker.get_position_avg_entry_price("SOXL") == 28.50


def test_robinhood_broker_reads_nested_equity_position_values():
    client = FakeMcpClient({
        "get_equity_positions": {
            "data": {
                "positions": [
                    {
                        "symbol": "TSLL",
                        "quantity": "2",
                        "average_price": {"amount": "12.14"},
                        "market_value": {"amount": "25.00"},
                        "cost_basis": {"amount": "24.28"},
                        "unrealized_gain_loss": {"amount": "0.72"},
                    }
                ]
            }
        }
    })
    broker = RobinhoodMcpBroker(client=client)

    position = broker.get_position("TSLL")

    assert position.qty == 2
    assert position.avg_entry_price == 12.14
    assert position.market_value == 25.00
    assert position.cost_basis == 24.28
    assert position.unrealized_pl == 0.72


def test_robinhood_broker_reads_sellable_and_pending_sell_quantities():
    client = FakeMcpClient({
        "get_equity_positions": {
            "data": {
                "positions": [
                    {
                        "symbol": "NVDL",
                        "quantity": "1.000000",
                        "average_buy_price": "32.070000",
                        "shares_available_for_sells": "0.000000",
                        "shares_held_for_sells": "1.000000",
                    }
                ]
            }
        }
    })
    broker = RobinhoodMcpBroker(client=client)

    position = broker.get_position("NVDL")

    assert position.qty == 1
    assert position.sellable_qty == 0
    assert position.pending_sell_qty == 1
    assert broker.get_position_qty("NVDL") == 1
    assert broker.get_position_sellable_qty("NVDL") == 0
    assert broker.get_position_pending_sell_qty("NVDL") == 1


def test_robinhood_order_disabled_does_not_review_or_place():
    client = FakeMcpClient({})
    broker = RobinhoodMcpBroker(client=client)

    assert broker.buy_market("SOXL", 3) is None
    assert client.calls == []


def test_robinhood_enabled_order_reviews_then_places(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "review_equity_order": {"order_checks": []},
        "place_equity_order": {
            "id": "order-1",
            "state": "filled",
            "filled_quantity": "3",
            "average_price": "20.25",
        },
    })
    broker = RobinhoodMcpBroker(client=client)

    order = broker.buy_market("SOXL", 3)

    assert order.id == "order-1"
    assert order.status == "filled"
    assert order.filled_qty == 3
    assert order.filled_avg_price == 20.25
    assert [call[0] for call in client.calls] == [
        "review_equity_order",
        "place_equity_order",
    ]
    assert client.calls[0][1]["account_number"] == "RH123"
    assert client.calls[0][1]["type"] == "market"
    assert client.calls[0][1]["market_hours"] == "regular_hours"


def test_robinhood_order_reads_nested_order_values(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "review_equity_order": {"order_checks": []},
        "place_equity_order": {
            "data": {
                "order": {
                    "order_id": "order-3",
                    "status": "filled",
                    "filled_quantity": {"amount": "1"},
                    "average_price": {"amount": "12.14"},
                }
            }
        },
    })
    broker = RobinhoodMcpBroker(client=client)

    order = broker.buy_market("TSLL", 1)

    assert order.id == "order-3"
    assert order.status == "filled"
    assert order.filled_qty == 1
    assert order.filled_avg_price == 12.14


def test_robinhood_order_without_status_or_fill_is_not_confirmed(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "review_equity_order": {"order_checks": []},
        "place_equity_order": {"data": {}, "guide": {}},
    })
    broker = RobinhoodMcpBroker(client=client)

    order = broker.buy_market("TSLL", 1)

    assert order is None
    assert [call[0] for call in client.calls] == [
        "review_equity_order",
        "place_equity_order",
    ]


def test_robinhood_review_alert_dict_is_extracted():
    alert_texts = RobinhoodMcpBroker._review_alert_texts({
        "data": {
            "order_checks": {
                "alertType": "EQUITY_SUITABILITY",
                "equitySuitabilityAlertDetails": {
                    "brokerageAccountType": "INDIVIDUAL",
                },
            }
        }
    })

    assert alert_texts == [
        "EQUITY_SUITABILITY "
        "(equitySuitabilityAlertDetails={brokerageAccountType:INDIVIDUAL})"
    ]


def test_robinhood_order_blocks_review_alert_before_place(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "review_equity_order": {
            "data": {
                "order_checks": {
                    "alertType": "EQUITY_SUITABILITY",
                    "equitySuitabilityAlertDetails": {
                        "brokerageAccountType": "INDIVIDUAL",
                    },
                }
            }
        },
        "place_equity_order": {
            "id": "order-should-not-place",
            "state": "filled",
            "filled_quantity": "1",
        },
    })
    broker = RobinhoodMcpBroker(client=client)

    order = broker.buy_market("TSLL", 1)

    assert order is None
    assert [call[0] for call in client.calls] == ["review_equity_order"]


def test_robinhood_sell_skips_when_position_is_already_held_for_sell(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "get_equity_positions": {
            "positions": [
                {
                    "symbol": "NVDL",
                    "quantity": "1.000000",
                    "average_buy_price": "32.070000",
                    "shares_available_for_sells": "0.000000",
                    "shares_held_for_sells": "1.000000",
                }
            ]
        },
        "review_equity_order": {"order_checks": []},
        "place_equity_order": {
            "id": "order-should-not-place",
            "state": "filled",
            "filled_quantity": "1",
        },
    })
    broker = RobinhoodMcpBroker(client=client)

    assert broker.sell_market("NVDL", 1) is None
    assert [call[0] for call in client.calls] == ["get_equity_positions"]


def test_robinhood_order_uses_configured_market_hours(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "extended_hours")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "get_equity_quotes": {
            "quotes": [
                {
                    "symbol": "SOXL",
                    "ask_price": "20.25",
                    "bid_price": "20.20",
                }
            ]
        },
        "review_equity_order": {"order_checks": []},
        "place_equity_order": {
            "id": "order-2",
            "state": "filled",
            "filled_quantity": "3",
            "average_price": "20.25",
        },
    })
    broker = RobinhoodMcpBroker(client=client)

    broker.buy_market("SOXL", 3)

    review_call = client.calls[1][1]
    place_call = client.calls[2][1]
    assert review_call["market_hours"] == "extended_hours"
    assert place_call["market_hours"] == "extended_hours"
    assert review_call["type"] == "limit"
    assert place_call["type"] == "limit"
    assert review_call["limit_price"] == "20.25"
    assert place_call["limit_price"] == "20.25"


def test_regular_close_orders_route_to_extended_hours(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "regular_hours")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_EXTEND_CLOSE_ORDERS", True)
    et = ZoneInfo("America/New_York")
    broker = RobinhoodMcpBroker(client=FakeMcpClient({}))

    assert broker._market_hours_for_order(
        datetime(2026, 7, 7, 15, 59, tzinfo=et)
    ) == "regular_hours"
    assert broker._market_hours_for_order(
        datetime(2026, 7, 7, 16, 0, tzinfo=et)
    ) == "extended_hours"
    assert broker._market_hours_for_order(
        datetime(2026, 7, 7, 16, 5, tzinfo=et)
    ) == "extended_hours"
    assert broker._market_hours_for_order(
        datetime(2026, 7, 7, 16, 5, 1, tzinfo=et)
    ) == "regular_hours"


def test_buy_and_sell_use_close_order_market_hours_override(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "get_equity_quotes": {
            "quotes": [
                {
                    "symbol": "SOXL",
                    "ask_price": "165.30",
                    "bid_price": "165.20",
                }
            ]
        },
        "get_equity_positions": {
            "positions": [
                {
                    "symbol": "SOXL",
                    "quantity": "1",
                    "average_cost": "165.28",
                }
            ]
        },
        "review_equity_order": {"order_checks": []},
        "place_equity_order": {
            "id": "order-4",
            "state": "filled",
            "filled_quantity": "1",
            "average_price": "165.28",
        },
    })
    broker = RobinhoodMcpBroker(client=client)
    broker._market_hours_for_order = lambda: "extended_hours"

    broker.buy_market("SOXL", 1)
    broker.sell_market("SOXL", 1)

    review_calls = [
        args
        for name, args in client.calls
        if name == "review_equity_order"
    ]
    assert [call["side"] for call in review_calls] == ["buy", "sell"]
    assert [call["market_hours"] for call in review_calls] == [
        "extended_hours",
        "extended_hours",
    ]
    assert [call["type"] for call in review_calls] == ["limit", "limit"]
    assert [call["limit_price"] for call in review_calls] == ["165.30", "165.20"]


def test_all_day_orders_use_limit_price_from_quote(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "ENABLED")
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "all_day_hours")
    monkeypatch.setattr("core.config.Config.ALLOW_LIVE_TRADING", True)
    client = FakeMcpClient({
        "get_equity_quotes": {
            "quotes": [
                {
                    "symbol": "SOXL",
                    "ask_price": "151.12",
                    "bid_price": "151.00",
                }
            ]
        },
        "review_equity_order": {"order_checks": []},
        "place_equity_order": {
            "id": "order-all-day",
            "state": "filled",
            "filled_quantity": "1",
            "average_price": "151.12",
        },
    })
    broker = RobinhoodMcpBroker(client=client)

    broker.buy_market("SOXL", 1)

    review_call = [
        args
        for name, args in client.calls
        if name == "review_equity_order"
    ][0]
    assert review_call["market_hours"] == "all_day_hours"
    assert review_call["type"] == "limit"
    assert review_call["limit_price"] == "151.12"


def test_robinhood_market_hours_validation_rejects_unknown_value(monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_MARKET_HOURS", "after_hours")

    with pytest.raises(RuntimeError, match="ROBINHOOD_MARKET_HOURS"):
        Config.validate_security()
