import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from core.config import Config
from core.logger import setup_logger
from execution.mcp_client import StreamableHttpMcpClient

logger = setup_logger()


@dataclass
class RobinhoodPosition:
    symbol: str
    qty: float
    avg_entry_price: float
    sellable_qty: float | None = None
    pending_sell_qty: float = 0.0
    market_value: float = 0.0
    cost_basis: float = 0.0
    unrealized_pl: float = 0.0
    raw: Any = None


@dataclass
class RobinhoodOrder:
    id: str | None = None
    status: str = ""
    filled_qty: float = 0.0
    filled_avg_price: float | None = None
    raw: Any = None


class RobinhoodMcpBroker:
    def __init__(self, client=None):
        Config.validate_security()
        self.client = client or StreamableHttpMcpClient(
            Config.ROBINHOOD_MCP_URL,
            token=Config.ROBINHOOD_MCP_TOKEN,
        )
        self.account_number = Config.ROBINHOOD_ACCOUNT_NUMBER
        self.order_mode = Config.ROBINHOOD_ORDER_MODE
        self.market_hours = Config.ROBINHOOD_MARKET_HOURS
        logger.info(
            "Robinhood MCP broker initialized | "
            f"mode={self.order_mode} | market_hours={self.market_hours} | "
            f"url={Config.ROBINHOOD_MCP_URL}"
        )

    def orders_enabled(self) -> bool:
        return self.order_mode == "ENABLED"

    def get_cash(self) -> float:
        portfolio = self._portfolio()
        cash = self._first_number(
            portfolio,
            (
                "cash",
                "cash_available_for_trade",
                "available_cash",
                "cash_balance",
            ),
            default=None,
        )
        if cash is not None:
            return cash
        return self._first_number(
            portfolio,
            (
                "buying_power",
                "stock_buying_power",
                "equity_buying_power",
            ),
        )

    def get_equity(self) -> float:
        portfolio = self._portfolio()
        return self._first_number(
            portfolio,
            (
                "total_equity",
                "equity",
                "portfolio_equity",
                "market_value",
                "total_market_value",
                "total_value",
                "net_liquidation",
            ),
        )

    def get_buying_power(self) -> float:
        portfolio = self._portfolio()
        return self._first_number(
            portfolio,
            (
                "buying_power",
                "stock_buying_power",
                "equity_buying_power",
                "cash_available_for_trade",
                "cash",
            ),
        )

    def get_position(self, symbol: str):
        symbol = symbol.upper()
        for position in self._positions():
            if position.symbol.upper() == symbol:
                return position
        return None

    def get_position_qty(self, symbol: str) -> int:
        position = self.get_position(symbol)
        if position is None:
            return 0
        return int(float(position.qty))

    def get_position_sellable_qty(self, symbol: str) -> int:
        position = self.get_position(symbol)
        if position is None:
            return 0
        if position.sellable_qty is None:
            return int(float(position.qty))
        return int(float(position.sellable_qty))

    def get_position_pending_sell_qty(self, symbol: str) -> int:
        position = self.get_position(symbol)
        if position is None:
            return 0
        return int(float(position.pending_sell_qty or 0))

    def get_position_avg_entry_price(self, symbol: str) -> float | None:
        position = self.get_position(symbol)
        if position is None:
            return None
        return float(position.avg_entry_price)

    def has_position(self, symbol: str) -> bool:
        return self.get_position_qty(symbol) > 0

    def cancel_open_orders(self):
        logger.warning("Robinhood MCP open-order cancellation skipped; cancel manually if needed.")

    def buy_market(self, symbol: str, shares: int):
        return self._market_order("buy", symbol, shares)

    def sell_market(self, symbol: str, shares: int):
        position = self.get_position(symbol)
        actual_qty = int(float(position.qty)) if position is not None else 0
        if actual_qty <= 0:
            logger.warning(f"SELL skipped {symbol}: no Robinhood position")
            return None
        sellable_qty = (
            int(float(position.sellable_qty))
            if position.sellable_qty is not None
            else actual_qty
        )
        if sellable_qty <= 0:
            pending_sell_qty = int(float(position.pending_sell_qty or 0))
            if pending_sell_qty > 0:
                logger.warning(
                    f"SELL skipped {symbol}: Robinhood has {pending_sell_qty} "
                    "share(s) already held for an open sell order"
                )
            else:
                logger.warning(f"SELL skipped {symbol}: no sellable Robinhood shares")
            return None
        return self._market_order("sell", symbol, min(shares, sellable_qty))

    def wait_for_order_fill(self, order, timeout_seconds: int = 30):
        order_id = getattr(order, "id", None)
        if not order_id:
            return order

        start = time.time()
        last_order = order
        while time.time() - start < timeout_seconds:
            try:
                result = self._call(
                    "get_equity_orders",
                    {
                        "account_number": self._require_account_number(),
                        "order_id": order_id,
                    },
                )
                last_order = self._order_from_result(result, fallback_id=order_id)
            except Exception as exc:
                logger.warning(f"Robinhood order fill check failed for {order_id}: {exc}")
                break

            status = str(last_order.status or "").lower()
            if status == "filled" and float(last_order.filled_qty or 0) > 0:
                return last_order
            if status in {"cancelled", "canceled", "expired", "rejected", "failed", "voided"}:
                return last_order
            time.sleep(2)
        return last_order

    def wait_for_position(self, symbol: str, min_qty: int = 1, timeout_seconds: int = 20):
        start = time.time()
        while time.time() - start < timeout_seconds:
            qty = self.get_position_qty(symbol)
            if qty >= min_qty:
                return qty
            time.sleep(2)
        return 0

    def _market_order(self, side: str, symbol: str, shares: int):
        if shares <= 0:
            logger.warning(f"{side.upper()} skipped {symbol}: shares <= 0")
            return None

        if self.order_mode == "DISABLED":
            logger.warning(
                f"Robinhood {side.upper()} skipped {symbol}: ROBINHOOD_ORDER_MODE=DISABLED"
            )
            return None

        market_hours = self._market_hours_for_order()
        args = {
            "account_number": self._require_account_number(),
            "symbol": symbol.upper(),
            "side": side,
            "quantity": str(int(shares)),
            "time_in_force": "gfd",
            "market_hours": market_hours,
        }
        args.update(self._order_type_args(side, symbol, market_hours))

        review = self._call("review_equity_order", args)
        self._log_order_review(symbol, side, shares, review)
        review_alerts = self._review_alert_texts(review)
        if review_alerts:
            logger.error(
                f"ROBINHOOD {side.upper()} blocked by review alerts | "
                f"{symbol} | shares={shares} | alerts={'; '.join(review_alerts)}"
            )
            return None

        if self.order_mode == "REVIEW":
            logger.warning(
                f"Robinhood {side.upper()} reviewed but not placed | "
                "ROBINHOOD_ORDER_MODE=REVIEW"
            )
            return None

        self._validate_live_order_gate()
        order_args = dict(args)
        order_args["ref_id"] = str(uuid.uuid4())
        result = self._call("place_equity_order", order_args)
        order = self._order_from_result(result, fallback_id=order_args["ref_id"])
        if not self._order_confirmed_by_robinhood(order, order_args["ref_id"]):
            logger.error(
                f"ROBINHOOD {side.upper()} not confirmed | {symbol} | shares={shares} | "
                f"ref_id={order_args['ref_id']} | "
                f"status={order.status or 'unknown'} | "
                f"filled_qty={order.filled_qty:g}"
            )
            return None

        logger.info(
            f"ROBINHOOD {side.upper()} submitted | {symbol} | shares={shares} | "
            f"order_id={order.id or 'unknown'} | "
            f"status={order.status or 'unknown'} | "
            f"filled_qty={order.filled_qty:g} | "
            f"filled_avg_price={self._format_optional_price(order.filled_avg_price)}"
        )
        return order

    def _order_type_args(self, side: str, symbol: str, market_hours: str) -> dict:
        if market_hours == "regular_hours":
            return {"type": "market"}

        limit_price = self._marketable_limit_price(side, symbol)
        logger.info(
            f"Robinhood {side.upper()} routed as marketable limit | "
            f"{symbol.upper()} | market_hours={market_hours} | "
            f"limit_price={limit_price}"
        )
        return {
            "type": "limit",
            "limit_price": limit_price,
        }

    def _marketable_limit_price(self, side: str, symbol: str) -> str:
        quote = self._quote_for_symbol(symbol)
        if side == "buy":
            price = self._optional_number(
                quote,
                (
                    "ask_price",
                    "ask",
                    "last_extended_hours_trade_price",
                    "last_trade_price",
                    "last_price",
                    "mark_price",
                    "price",
                ),
            )
            if price is None:
                raise RuntimeError(f"{symbol.upper()}: quote did not include a buy price.")
        else:
            price = self._optional_number(
                quote,
                (
                    "bid_price",
                    "bid",
                    "last_extended_hours_trade_price",
                    "last_trade_price",
                    "last_price",
                    "mark_price",
                    "price",
                ),
            )
            if price is None:
                raise RuntimeError(f"{symbol.upper()}: quote did not include a sell price.")
        return f"{price:.2f}"

    def _quote_for_symbol(self, symbol: str) -> dict:
        result = self._call("get_equity_quotes", {"symbols": [symbol.upper()]})
        quotes = self._extract_items(result, ("quotes", "results", "items", "data"))
        for quote in quotes:
            if not isinstance(quote, dict):
                continue
            quote_symbol = str(
                self._first_value(quote, ("symbol", "ticker", "chain_symbol")) or ""
            ).upper()
            if not quote_symbol or quote_symbol == symbol.upper():
                return quote
        if isinstance(result, dict):
            return result
        raise RuntimeError(f"{symbol.upper()}: quote lookup did not return a quote.")

    @staticmethod
    def _order_confirmed_by_robinhood(order, ref_id: str) -> bool:
        status = str(getattr(order, "status", "") or "").strip()
        filled_qty = float(getattr(order, "filled_qty", 0) or 0)
        filled_avg_price = getattr(order, "filled_avg_price", None)
        order_id = getattr(order, "id", None)

        if status or filled_qty > 0 or filled_avg_price is not None:
            return True
        return bool(order_id and order_id != ref_id)

    def _market_hours_for_order(self, now=None) -> str:
        if self.market_hours != "regular_hours":
            return self.market_hours
        if not Config.ROBINHOOD_EXTEND_CLOSE_ORDERS:
            return self.market_hours

        now = now or datetime.now(ZoneInfo(Config.MARKET_TIMEZONE))
        if not Config.session_allows_day(now):
            return self.market_hours

        close_start = self._time_for(now, Config.session_data_end_for_day(now))
        close_route_stop = self._time_for(now, Config.session_order_stop_for_day(now))
        if close_start <= now <= close_route_stop:
            logger.info(
                "Robinhood order routed as extended_hours during regular close window"
            )
            return "extended_hours"
        return self.market_hours

    @staticmethod
    def _time_for(day, hhmm: str):
        hour, minute = [int(part) for part in hhmm.split(":", 1)]
        return day.replace(hour=hour, minute=minute, second=0, microsecond=0)

    def _portfolio(self):
        return self._call(
            "get_portfolio",
            {"account_number": self._require_account_number()},
        )

    def _positions(self):
        positions = []
        cursor = None
        while True:
            args = {"account_number": self._require_account_number()}
            if cursor:
                args["cursor"] = cursor
            result = self._call("get_equity_positions", args)
            for item in self._extract_items(result, ("positions", "results", "items")):
                position = self._position_from_item(item)
                if position and position.qty > 0:
                    positions.append(position)
            cursor = self._next_cursor(result)
            if not cursor:
                break
        return positions

    def _position_from_item(self, item):
        symbol = self._first_value(item, ("symbol", "ticker", "chain_symbol"))
        quantity = self._first_number(item, ("quantity", "qty", "shares"))
        if not symbol or quantity <= 0:
            return None
        avg_entry = self._first_number(
            item,
            ("average_cost", "avg_entry_price", "average_buy_price", "average_price"),
            default=0.0,
        )
        sellable_qty = self._optional_number(
            item,
            (
                "shares_available_for_sells",
                "shares_available_for_sell",
                "shares_can_sell",
                "quantity_available",
            ),
        )
        pending_sell_qty = self._first_number(
            item,
            (
                "shares_held_for_sells",
                "shares_held_for_sell",
                "shares_pending_sell",
                "sharesPendingSell",
            ),
            default=0.0,
        )
        market_value = self._first_number(item, ("market_value", "equity"), default=0.0)
        cost_basis = self._first_number(item, ("cost_basis",), default=quantity * avg_entry)
        unrealized_pl = self._first_number(
            item,
            ("unrealized_pl", "unrealized_gain_loss", "total_return"),
            default=market_value - cost_basis if market_value else 0.0,
        )
        return RobinhoodPosition(
            symbol=str(symbol).upper(),
            qty=quantity,
            avg_entry_price=avg_entry,
            sellable_qty=sellable_qty,
            pending_sell_qty=pending_sell_qty,
            market_value=market_value,
            cost_basis=cost_basis,
            unrealized_pl=unrealized_pl,
            raw=item,
        )

    def _order_from_result(self, result, fallback_id=None):
        item = self._first_order_item(result)
        return RobinhoodOrder(
            id=self._first_value(item, ("id", "order_id", "ref_id")) or fallback_id,
            status=str(self._first_value(item, ("state", "status")) or ""),
            filled_qty=self._first_number(
                item,
                ("filled_quantity", "filled_qty", "cumulative_quantity", "quantity"),
                default=0.0,
            ),
            filled_avg_price=self._optional_number(
                item,
                ("average_price", "filled_avg_price", "average_fill_price", "price"),
            ),
            raw=result,
        )

    def _first_order_item(self, result):
        items = self._extract_items(result, ("orders", "results", "items"))
        if items:
            return items[0]
        return result if isinstance(result, dict) else {}

    def _call(self, tool_name: str, arguments: dict):
        return self.client.call_tool(tool_name, arguments)

    def _require_account_number(self):
        if not self.account_number:
            self.account_number = self._discover_account_number()
        return self.account_number

    def _discover_account_number(self):
        result = self._call("get_accounts", {})
        accounts = self._extract_items(
            result,
            ("accounts", "brokerage_accounts", "results", "items", "data"),
        )
        account_numbers = []
        for account in accounts:
            if not isinstance(account, dict):
                continue
            account_number = self._first_value(
                account,
                (
                    "account_number",
                    "accountNumber",
                    "brokerage_account_number",
                    "brokerageAccountNumber",
                    "account_id",
                    "accountId",
                    "id",
                    "number",
                ),
            )
            if account_number:
                account_numbers.append(str(account_number))

        unique_numbers = sorted(set(account_numbers))
        if len(unique_numbers) == 1:
            logger.info(
                "Robinhood account number discovered from MCP get_accounts | "
                f"account={self._mask_account_number(unique_numbers[0])}"
            )
            return unique_numbers[0]
        if not unique_numbers:
            raise RuntimeError(
                "Robinhood MCP get_accounts did not return an account number. "
                "Set ROBINHOOD_ACCOUNT_NUMBER in .env or macOS Keychain."
            )
        raise RuntimeError(
            "Multiple Robinhood accounts were returned. Set ROBINHOOD_ACCOUNT_NUMBER "
            "to the account you want the bot to use."
        )

    @staticmethod
    def _mask_account_number(account_number: str) -> str:
        if len(account_number) <= 4:
            return "****"
        return f"****{account_number[-4:]}"

    def _validate_live_order_gate(self):
        if not Config.ALLOW_LIVE_TRADING:
            raise RuntimeError(
                "Robinhood order placement blocked: ALLOW_LIVE_TRADING=false."
            )

    def _log_order_review(self, symbol: str, side: str, shares: int, review):
        alert_texts = self._review_alert_texts(review)
        if alert_texts:
            logger.warning(
                f"Robinhood {side.upper()} review | {symbol} | shares={shares} | "
                f"alerts={'; '.join(alert_texts)}"
            )
        else:
            logger.info(f"Robinhood {side.upper()} review passed | {symbol} | shares={shares}")

    @classmethod
    def _review_alert_texts(cls, review) -> list[str]:
        alerts = cls._extract_items(review, ("alerts", "order_checks", "checks"))
        if alerts:
            return [cls._alert_text(alert) for alert in alerts]

        checks = cls._first_value(review, ("order_checks", "alerts", "checks"))
        if isinstance(checks, dict) and checks:
            return [cls._alert_text(checks)]
        return []

    @classmethod
    def _alert_text(cls, alert) -> str:
        if not isinstance(alert, dict):
            return str(alert)

        message = cls._first_value(alert, ("detail", "message", "title", "alertType"))
        details = []
        for key, value in alert.items():
            if key in {"detail", "message", "title", "alertType"}:
                continue
            details.append(f"{key}={cls._compact_alert_value(value)}")

        text = str(message or alert)
        if details:
            text = f"{text} ({', '.join(details)})"
        return text

    @classmethod
    def _compact_alert_value(cls, value) -> str:
        if isinstance(value, dict):
            parts = [
                f"{key}:{cls._compact_alert_value(nested)}"
                for key, nested in value.items()
            ]
            return "{" + ", ".join(parts) + "}"
        if isinstance(value, list):
            return "[" + ", ".join(cls._compact_alert_value(item) for item in value) + "]"
        return str(value)

    @staticmethod
    def _format_optional_price(value) -> str:
        if value is None:
            return "unknown"
        return f"{float(value):.4f}"

    @classmethod
    def _extract_items(cls, data, keys: tuple[str, ...]):
        if isinstance(data, list):
            return data
        if not isinstance(data, dict):
            return []
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return value
        for value in data.values():
            if isinstance(value, dict):
                items = cls._extract_items(value, keys)
                if items:
                    return items
        return []

    @classmethod
    def _next_cursor(cls, data):
        if not isinstance(data, dict):
            return None
        for key in ("next_cursor", "cursor"):
            if data.get(key):
                return data[key]
        next_url = data.get("next")
        if isinstance(next_url, str) and "cursor=" in next_url:
            return next_url.split("cursor=", 1)[1].split("&", 1)[0]
        return None

    @classmethod
    def _first_number(cls, data, keys: tuple[str, ...], default: float = 0.0) -> float:
        value = cls._first_value(data, keys)
        if value is None:
            return default
        if isinstance(value, dict):
            value = cls._first_value(value, ("amount", "value", *keys))
        try:
            return float(str(value).replace(",", "").replace("$", ""))
        except (TypeError, ValueError):
            return default

    @classmethod
    def _optional_number(cls, data, keys: tuple[str, ...]) -> float | None:
        value = cls._first_value(data, keys)
        if value is None:
            return None
        if isinstance(value, dict):
            value = cls._first_value(value, ("amount", "value", *keys))
        try:
            return float(str(value).replace(",", "").replace("$", ""))
        except (TypeError, ValueError):
            return None

    @classmethod
    def _first_value(cls, data, keys: tuple[str, ...]):
        if not isinstance(data, dict):
            return None
        for key in keys:
            if key in data and data[key] not in (None, ""):
                return data[key]
        for value in data.values():
            if isinstance(value, dict):
                found = cls._first_value(value, keys)
                if found not in (None, ""):
                    return found
        return None
