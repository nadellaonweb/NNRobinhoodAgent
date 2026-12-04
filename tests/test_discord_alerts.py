from alerts.discord_alerts import DiscordAlerts
from datetime import datetime
from zoneinfo import ZoneInfo


class CapturingAlerts(DiscordAlerts):
    def __init__(self):
        self.messages = []
        self.embeds = []
        self.webhook_url = None

    def send(self, message: str):
        self.messages.append(message)

    def send_embed(self, embed: dict):
        self.embeds.append(embed)
        return True


def field_value(embed: dict, name: str) -> str:
    for field in embed["fields"]:
        if field["name"] == name:
            return field["value"]
    raise AssertionError(f"Missing embed field: {name}")


def test_trade_entry_without_targets_shows_trailing_stop_exit():
    alerts = CapturingAlerts()

    alerts.trade_entry(
        symbol="SOXL",
        shares=175,
        price=170.38,
        stop=166.22,
        target=None,
        target_1=None,
        time="TEST",
        setup="MOST_CROSSOVER",
    )

    message = alerts.messages[0]
    assert "Target1: n/a" in message
    assert "Target2: n/a" in message
    assert "Exit: indicator sell signal" in message
    assert "$0.00" not in message


def test_ripster_long_position_alert_uses_requested_template():
    alerts = CapturingAlerts()

    alerts.ripster_long_position_alert(
        symbol="LITE",
        side="BUY",
        price=35,
        time="2026-08-12 10:00 ET",
        condition="MA Cloud 2 BUY above EMA Cloud 3",
    )

    embed = alerts.embeds[0]
    assert embed["title"] == "OPEN LONG - LITE"
    assert embed["color"] == 0x2ecc71
    assert field_value(embed, "Action") == "**OPEN** **LONG** Position"
    assert field_value(embed, "Ticker") == "**LITE**"
    assert field_value(embed, "Price") == "**$35.00**"
    assert field_value(embed, "Time") == "2026-08-12 07:00:00 Phoenix (UTC-7)"
    assert field_value(embed, "Reason") == "MA Cloud 2 BUY above EMA Cloud 3"


def test_ripster_long_close_alert_uses_requested_template():
    alerts = CapturingAlerts()

    alerts.ripster_long_position_alert(
        symbol="LITE",
        side="SELL",
        price=35,
        time="2026-08-12 10:00 ET",
        condition="EMA Cloud 2 SELL",
    )

    embed = alerts.embeds[0]
    assert embed["title"] == "CLOSE LONG - LITE"
    assert embed["color"] == 0x3498db
    assert field_value(embed, "Action") == "**CLOSE** **LONG** Position"
    assert field_value(embed, "Ticker") == "**LITE**"
    assert field_value(embed, "Price") == "**$35.00**"
    assert field_value(embed, "Time") == "2026-08-12 07:00:00 Phoenix (UTC-7)"
    assert field_value(embed, "Reason") == "EMA Cloud 2 SELL"


def test_ripster_short_position_alert_uses_requested_template():
    alerts = CapturingAlerts()

    alerts.ripster_short_position_alert(
        symbol="NBIS",
        side="SELL",
        price=35,
        time="2026-08-12 10:00 ET",
        condition="MA Cloud 2 SELL below EMA Cloud 3",
    )

    embed = alerts.embeds[0]
    assert embed["title"] == "OPEN SHORT - NBIS"
    assert embed["color"] == 0xe74c3c
    assert field_value(embed, "Action") == "**OPEN** **SHORT** Position"
    assert field_value(embed, "Ticker") == "**NBIS**"
    assert field_value(embed, "Price") == "**$35.00**"
    assert field_value(embed, "Time") == "2026-08-12 07:00:00 Phoenix (UTC-7)"
    assert field_value(embed, "Reason") == "MA Cloud 2 SELL below EMA Cloud 3"


def test_ripster_short_close_alert_uses_requested_template():
    alerts = CapturingAlerts()

    alerts.ripster_short_position_alert(
        symbol="NBIS",
        side="BUY",
        price=35,
        time="2026-08-12 10:00 ET",
        condition="EMA Cloud 2 BUY",
    )

    embed = alerts.embeds[0]
    assert embed["title"] == "CLOSE SHORT - NBIS"
    assert embed["color"] == 0x3498db
    assert field_value(embed, "Action") == "**CLOSE** **SHORT** Position"
    assert field_value(embed, "Ticker") == "**NBIS**"
    assert field_value(embed, "Price") == "**$35.00**"
    assert field_value(embed, "Time") == "2026-08-12 07:00:00 Phoenix (UTC-7)"
    assert field_value(embed, "Reason") == "EMA Cloud 2 BUY"


def test_ripster_alert_adds_timezone_to_plain_time():
    alerts = CapturingAlerts()

    alerts.ripster_long_position_alert(
        symbol="NBIS",
        side="BUY",
        price=35,
        time="2026-08-12 10:00",
        condition="EMA Cloud 2 BUY above EMA Cloud 3",
    )

    assert field_value(alerts.embeds[0], "Time") == "2026-08-12 07:00:00 Phoenix (UTC-7)"


def test_ripster_alert_preserves_timestamp_timezone():
    alerts = CapturingAlerts()

    alerts.ripster_short_position_alert(
        symbol="NBIS",
        side="SELL",
        price=35,
        time=datetime(2026, 8, 12, 10, 0, tzinfo=ZoneInfo("America/New_York")),
        condition="EMA Cloud 2 SELL below EMA Cloud 3",
    )

    assert field_value(alerts.embeds[0], "Time") == "2026-08-12 07:00:00 Phoenix (UTC-7)"


def test_plain_ripster_alert_formats_time_as_phoenix():
    alerts = CapturingAlerts()

    alerts.ripster_ema_cloud_alert(
        symbol="NBIS",
        signal="BUY",
        price=35,
        time="2026-08-12 10:00 ET",
        cloud="EMA Cloud 2",
        short_ma=34,
        long_ma=33,
        reason="test",
    )

    assert "Time:   2026-08-12 07:00:00 Phoenix (UTC-7)" in alerts.messages[0]


def test_most_daily_report_formats_open_position_table():
    alerts = CapturingAlerts()

    alerts.most_daily_report({
        "date": "2026-06-04",
        "mode": "ROBINHOOD_AGENTIC",
        "total_trades": 0,
        "buy_trades": 0,
        "sell_trades": 0,
        "total_investment": 0,
        "total_profit": 0,
        "total_loss": 0,
        "realized_pnl": 0,
        "trades": [],
        "positions": [
            {
                "symbol": "TECL",
                "qty": 30,
                "avg_entry": 267.73,
                "current_price": 273.75,
                "cost_basis": 8031.9,
                "total_pl": -125.45,
            },
        ],
    })

    message = alerts.messages[0]
    assert "Open Positions:\n```text" in message
    assert "Ticker  QTY   Avg Entry   Current Price   Cost Basis   Total P/L" in message
    assert "TECL" in message
    assert "30" in message
    assert "$267.73" in message
    assert "$273.75" in message
    assert "$8031.90" in message
    assert "$-125.45" in message


def test_most_weekly_report_formats_ticker_summary():
    alerts = CapturingAlerts()

    alerts.most_weekly_report({
        "week_start": "2026-06-01",
        "week_end": "2026-06-05",
        "mode": "ROBINHOOD_AGENTIC",
        "total_trades": 4,
        "buy_trades": 2,
        "sell_trades": 2,
        "wins": 1,
        "losses": 1,
        "total_investment": 2000,
        "total_profit": 60,
        "total_loss": 20,
        "realized_pnl": 40,
        "symbols": [
            {
                "symbol": "SOXL",
                "buys": 1,
                "sells": 1,
                "shares_bought": 10,
                "shares_sold": 10,
                "investment": 1000,
                "realized_pnl": 60,
            }
        ],
        "trades": [
            {
                "trade_day": "2026-06-05",
                "symbol": "SOXL",
                "side": "SELL",
                "shares": 10,
                "price": 106,
                "pnl": 60,
            }
        ],
    })

    message = alerts.messages[0]
    assert "**MOST-ONLY WEEKLY REPORT**" in message
    assert "Week: `2026-06-01` to `2026-06-05`" in message
    assert "Net Realized PnL: `$40.00`" in message
    assert "Ticker  Buys  Sells  Bought  Sold   Investment   Realized P/L" in message
    assert "SOXL" in message
    assert "$1000.00" in message
    assert "$60.00" in message
