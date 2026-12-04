import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from alerts.discord_alerts import DiscordAlerts
from core.config import Config
from core.logger import setup_logger
from execution.broker_factory import create_broker
from strategy.regime_filter import RegimeFilter

logger = setup_logger()


class MostLiveAgent:
    name = "MOST Live Agent"
    default_setup = "SIGNAL_ENTRY"
    state_path = "results/most_paper_state.json"
    required_regime = RegimeFilter.BULLISH
    max_trades_per_day = Config.MAX_TRADES_PER_DAY
    alert_env_var = "MOST_DISCORD_WEBHOOK_URL"
    alert_label = None

    def __init__(self):
        self.broker = create_broker()
        self.alerts = DiscordAlerts(
            env_var=self.alert_env_var,
            label=self.alert_label,
        )
        self.state_file = Path(self.state_path)
        self.max_trades_per_day = Config.MAX_TRADES_PER_DAY
        self.positions = {}
        self.daily_trades = []
        self.entry_counts = {}
        self.entry_alerts = {}
        self.report_sent_days = []
        self.report_sent_weeks = []
        self.load_state()

    @staticmethod
    def week_bounds(day):
        day = pd.Timestamp(day).date()
        week_start = day - timedelta(days=day.weekday())
        week_end = week_start + timedelta(days=4)
        return week_start, week_end

    @classmethod
    def week_key(cls, day) -> str:
        week_start, week_end = cls.week_bounds(day)
        return f"{week_start}_{week_end}"

    def load_state(self):
        if not self.state_file.exists():
            return
        try:
            state = json.loads(self.state_file.read_text())
            self.positions = state.get("positions", {})
            today = pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).date()
            today_key = str(today)
            week_start, week_end = self.week_bounds(today)
            self.daily_trades = [
                trade for trade in state.get("daily_trades", [])
                if self.trade_in_window(trade, week_start, week_end)
            ]
            self.entry_counts = {
                day: count
                for day, count in state.get("entry_counts", {}).items()
                if day == today_key
            }
            self.entry_alerts = {
                day: symbols
                for day, symbols in state.get("entry_alerts", {}).items()
                if day == today_key
            }
            self.report_sent_days = [
                day for day in state.get("report_sent_days", [])
                if day == today_key
            ]
            current_week_key = self.week_key(today)
            self.report_sent_weeks = [
                week for week in state.get("report_sent_weeks", [])
                if week == current_week_key
            ]
            logger.info("Loaded MOST paper state")
        except Exception as exc:
            logger.warning(f"Failed to load MOST paper state: {exc}")

    @staticmethod
    def trade_day_value(trade: dict):
        value = trade.get("trade_day")
        if value:
            return pd.Timestamp(value).date()
        time_value = trade.get("time")
        if time_value:
            return pd.Timestamp(time_value).date()
        return None

    @classmethod
    def trade_in_window(cls, trade: dict, start_day, end_day) -> bool:
        trade_day = cls.trade_day_value(trade)
        if trade_day is None:
            return False
        return start_day <= trade_day <= end_day

    def save_state(self):
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps(
                {
                    "positions": self.positions,
                    "daily_trades": self.daily_trades,
                    "entry_counts": self.entry_counts,
                    "entry_alerts": self.entry_alerts,
                    "report_sent_days": self.report_sent_days,
                    "report_sent_weeks": self.report_sent_weeks,
                },
                indent=2,
                default=float,
            ))
        except Exception as exc:
            logger.warning(f"Failed to save MOST paper state: {exc}")

    def save_position(
        self,
        symbol: str,
        entry_price: float,
        initial_qty: int | None = None,
        setup: str | None = None,
    ):
        self.positions[symbol] = {
            "entry_price": float(entry_price),
            "position_fraction": Config.MOST_POSITION_FRACTION,
            "capital_cap": Config.MOST_LIVE_CAPITAL_CAP,
            "order_size": Config.order_size_for_symbol(symbol),
            "setup": setup or self.default_setup,
        }
        if initial_qty is not None:
            self.positions[symbol]["initial_qty"] = int(initial_qty)
        self.save_state()

    def open_exposure_value(self) -> float:
        exposure = 0.0
        for position in self.positions.values():
            entry_price = float(position.get("entry_price", 0) or 0)
            qty = int(position.get("initial_qty", 0) or 0)
            exposure += entry_price * qty
        return exposure

    def calculate_entry_shares(
        self,
        symbol: str,
        price: float,
        enforce_buying_power: bool = True,
    ) -> int:
        fixed_order_size = Config.order_size_for_symbol(symbol)
        if fixed_order_size > 0:
            if not enforce_buying_power:
                logger.info(
                    f"{symbol}: sizing | fixed_order_size={fixed_order_size} | "
                    "enforce_buying_power=false"
                )
                return fixed_order_size

            buying_power = self.broker.get_buying_power()
            remaining_cap = max(
                Config.MOST_LIVE_CAPITAL_CAP - self.open_exposure_value(),
                0,
            )
            required_value = fixed_order_size * price
            shares = (
                fixed_order_size
                if required_value <= buying_power and required_value <= remaining_cap
                else 0
            )
            logger.info(
                f"{symbol}: sizing | fixed_order_size={fixed_order_size} | "
                f"required_value={required_value:.2f} | "
                f"buying_power={buying_power:.2f} | "
                f"remaining_cap={remaining_cap:.2f} | shares={shares}"
            )
            return shares

        account_equity = min(self.broker.get_equity(), Config.MOST_LIVE_CAPITAL_CAP)
        buying_power = self.broker.get_buying_power()
        max_position_value = account_equity * Config.MOST_POSITION_FRACTION
        if Config.MOST_MAX_POSITION_VALUE is not None:
            max_position_value = min(
                max_position_value,
                float(Config.MOST_MAX_POSITION_VALUE),
            )
        remaining_cap = max(Config.MOST_LIVE_CAPITAL_CAP - self.open_exposure_value(), 0)
        usable_position_value = min(max_position_value, buying_power, remaining_cap)

        shares = int(usable_position_value / price)

        logger.info(
            f"{symbol}: sizing | equity_basis={account_equity:.2f} | "
            f"position_value={usable_position_value:.2f} | "
            f"remaining_cap={remaining_cap:.2f} | shares={shares}"
        )
        return shares

    def entry_alert_sent(self, trade_day_key: str, symbol: str) -> bool:
        return symbol in self.entry_alerts.get(trade_day_key, [])

    def mark_entry_alert_sent(self, trade_day_key: str, symbol: str):
        symbols = self.entry_alerts.setdefault(trade_day_key, [])
        if symbol not in symbols:
            symbols.append(symbol)
        self.save_state()

    def record_trade(
        self,
        symbol: str,
        side: str,
        shares: int,
        price: float,
        reason: str,
        time,
        pnl: float = 0,
        setup: str = "",
        trade_day=None,
    ):
        trade_day = trade_day or pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).date()
        self.daily_trades.append({
            "symbol": symbol,
            "side": side.upper(),
            "shares": int(shares),
            "price": round(float(price), 2),
            "amount": round(float(shares) * float(price), 2),
            "reason": reason,
            "time": str(time),
            "trade_day": str(trade_day),
            "pnl": round(float(pnl), 2),
            "setup": setup,
        })
        self.save_state()

    def has_open_recorded_trade(self, trade_day_key: str, symbol: str) -> bool:
        buys = 0
        sells = 0
        for trade in self.daily_trades:
            if trade.get("trade_day") != trade_day_key or trade.get("symbol") != symbol:
                continue
            if trade.get("side") == "BUY":
                buys += int(trade.get("shares", 0))
            elif trade.get("side") == "SELL":
                sells += int(trade.get("shares", 0))
        return buys > sells

    def build_open_position_report_row(self, symbol: str) -> dict | None:
        try:
            position = self.broker.get_position(symbol)
        except Exception as exc:
            logger.warning(f"{symbol}: failed reading broker position for daily report: {exc}")
            position = None

        if position is not None:
            qty = int(float(getattr(position, "qty", 0) or 0))
            if qty <= 0:
                return None
            avg_entry = float(getattr(position, "avg_entry_price", 0) or 0)
            cost_basis = float(getattr(position, "cost_basis", qty * avg_entry) or 0)
            market_value = float(getattr(position, "market_value", 0) or 0)
            current_price = market_value / qty if market_value else avg_entry
            total_pl = float(getattr(position, "unrealized_pl", 0) or 0)
            return {
                "symbol": symbol,
                "qty": qty,
                "avg_entry": round(avg_entry, 2),
                "current_price": round(current_price, 2),
                "cost_basis": round(cost_basis, 2),
                "total_pl": round(total_pl, 2),
            }

        try:
            qty = self.broker.get_position_qty(symbol)
        except Exception as exc:
            logger.warning(f"{symbol}: failed reading position qty for daily report: {exc}")
            qty = 0

        if qty <= 0:
            return None

        avg_entry = self.broker.get_position_avg_entry_price(symbol) or 0
        cost_basis = int(qty) * float(avg_entry)
        return {
            "symbol": symbol,
            "qty": int(qty),
            "avg_entry": round(float(avg_entry), 2),
            "current_price": round(float(avg_entry), 2),
            "cost_basis": round(cost_basis, 2),
            "total_pl": 0.0,
        }

    def build_daily_report(self, report_day=None) -> dict:
        report_day = report_day or pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).date()
        report_day_key = str(report_day)
        trades = [
            trade for trade in self.daily_trades
            if trade.get("trade_day") == report_day_key
        ]
        buy_trades = [trade for trade in trades if trade.get("side") == "BUY"]
        sell_trades = [trade for trade in trades if trade.get("side") == "SELL"]
        total_investment = sum(float(trade.get("amount", 0)) for trade in buy_trades)
        total_profit = sum(
            float(trade.get("pnl", 0))
            for trade in sell_trades
            if float(trade.get("pnl", 0)) > 0
        )
        total_loss = sum(
            abs(float(trade.get("pnl", 0)))
            for trade in sell_trades
            if float(trade.get("pnl", 0)) < 0
        )

        positions = []
        for symbol in Config.most_symbols():
            position_row = self.build_open_position_report_row(symbol)
            if position_row is not None:
                positions.append(position_row)

        return {
            "mode": Config.MODE,
            "date": report_day_key,
            "total_trades": len(trades),
            "buy_trades": len(buy_trades),
            "sell_trades": len(sell_trades),
            "total_investment": round(total_investment, 2),
            "total_profit": round(total_profit, 2),
            "total_loss": round(total_loss, 2),
            "realized_pnl": round(total_profit - total_loss, 2),
            "trades": trades,
            "positions": positions,
        }

    def send_daily_report(self, report_day=None) -> bool:
        report_day = report_day or pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).date()
        report_day_key = str(report_day)

        if report_day_key in self.report_sent_days:
            logger.info(f"MOST-only daily report already sent for {report_day_key}")
            return False

        summary = self.build_daily_report(report_day)
        self.alerts.most_daily_report(summary)
        self.report_sent_days.append(report_day_key)
        self.save_state()
        logger.info(f"MOST-only daily report sent for {report_day_key}")
        return True

    def build_weekly_report(self, week_end_day=None) -> dict:
        week_end_day = week_end_day or pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).date()
        week_start, week_end = self.week_bounds(week_end_day)
        trades = [
            trade for trade in self.daily_trades
            if self.trade_in_window(trade, week_start, week_end)
        ]
        buy_trades = [trade for trade in trades if trade.get("side") == "BUY"]
        sell_trades = [trade for trade in trades if trade.get("side") == "SELL"]
        total_investment = sum(float(trade.get("amount", 0)) for trade in buy_trades)
        total_profit = sum(
            float(trade.get("pnl", 0))
            for trade in sell_trades
            if float(trade.get("pnl", 0)) > 0
        )
        total_loss = sum(
            abs(float(trade.get("pnl", 0)))
            for trade in sell_trades
            if float(trade.get("pnl", 0)) < 0
        )
        wins = sum(1 for trade in sell_trades if float(trade.get("pnl", 0)) > 0)
        losses = sum(1 for trade in sell_trades if float(trade.get("pnl", 0)) < 0)

        symbols = {}
        for trade in trades:
            symbol = trade.get("symbol", "UNKNOWN")
            row = symbols.setdefault(
                symbol,
                {
                    "symbol": symbol,
                    "buys": 0,
                    "sells": 0,
                    "shares_bought": 0,
                    "shares_sold": 0,
                    "investment": 0.0,
                    "realized_pnl": 0.0,
                },
            )
            shares = int(trade.get("shares", 0) or 0)
            amount = float(trade.get("amount", 0) or 0)
            if trade.get("side") == "BUY":
                row["buys"] += 1
                row["shares_bought"] += shares
                row["investment"] += amount
            elif trade.get("side") == "SELL":
                row["sells"] += 1
                row["shares_sold"] += shares
                row["realized_pnl"] += float(trade.get("pnl", 0) or 0)

        symbol_rows = []
        for row in sorted(symbols.values(), key=lambda item: item["symbol"]):
            row = dict(row)
            row["investment"] = round(row["investment"], 2)
            row["realized_pnl"] = round(row["realized_pnl"], 2)
            symbol_rows.append(row)

        return {
            "mode": Config.MODE,
            "week_start": str(week_start),
            "week_end": str(week_end),
            "week_key": self.week_key(week_end_day),
            "total_trades": len(trades),
            "buy_trades": len(buy_trades),
            "sell_trades": len(sell_trades),
            "wins": wins,
            "losses": losses,
            "total_investment": round(total_investment, 2),
            "total_profit": round(total_profit, 2),
            "total_loss": round(total_loss, 2),
            "realized_pnl": round(total_profit - total_loss, 2),
            "trades": trades,
            "symbols": symbol_rows,
        }

    def send_weekly_report(self, week_end_day=None) -> bool:
        week_end_day = week_end_day or pd.Timestamp.now(tz=Config.MARKET_TIMEZONE).date()
        week_key = self.week_key(week_end_day)

        if week_key in self.report_sent_weeks:
            logger.info(f"MOST-only weekly report already sent for {week_key}")
            return False

        summary = self.build_weekly_report(week_end_day)
        self.alerts.most_weekly_report(summary)
        self.report_sent_weeks.append(week_key)
        self.save_state()
        logger.info(f"MOST-only weekly report sent for {week_key}")
        return True

    def exit_position(
        self,
        symbol: str,
        shares: int,
        entry_price: float,
        exit_price: float,
        reason: str,
        time,
        clear_position: bool = True,
    ) -> bool:
        pnl = (exit_price - entry_price) * shares
        order = self.broker.sell_market(symbol, shares)
        if order is None:
            message = f"{symbol}: {reason} sell failed; keeping local position state"
            logger.error(message)
            self.alerts.agent_status("ERROR", message)
            return False

        self.alerts.trade_exit(
            symbol=symbol,
            shares=shares,
            entry=entry_price,
            exit_price=exit_price,
            pnl=pnl,
            reason=reason,
            time=time,
        )
        trade_day = pd.Timestamp(time).tz_convert(Config.MARKET_TIMEZONE).date()
        setup = self.positions.get(symbol, {}).get("setup", "")
        self.record_trade(
            symbol=symbol,
            side="SELL",
            shares=shares,
            price=exit_price,
            reason=reason,
            time=time,
            pnl=pnl,
            setup=setup,
            trade_day=trade_day,
        )
        if clear_position:
            self.positions.pop(symbol, None)
        self.save_state()
        return True

    def process_symbol(self, symbol: str, row: pd.Series, today_regime: str):
        trade_day_key = str(row["time_et"].date())
        self.entry_counts.setdefault(trade_day_key, 0)

        broker_qty = self.broker.get_position_qty(symbol)
        local_position = self.positions.get(symbol)

        # Sync: broker closed the position externally
        if broker_qty <= 0 and local_position is not None:
            logger.info(f"{symbol}: local position cleared - broker has no position")
            self.positions.pop(symbol, None)
            self.save_state()
            local_position = None

        if broker_qty > 0 and local_position is None:
            entry_price = self.broker.get_position_avg_entry_price(symbol) or float(row["close"])
            should_alert_recovered_entry = (
                self.entry_counts.get(trade_day_key, 0) > 0
                and not self.entry_alert_sent(trade_day_key, symbol)
            )
            logger.warning(
                f"{symbol}: broker position found without local state; "
                f"recovering management | qty={broker_qty} | entry={entry_price:.2f}"
            )
            setup = row.get("setup") or self.default_setup
            self.save_position(symbol, entry_price, initial_qty=broker_qty, setup=setup)
            if not self.has_open_recorded_trade(trade_day_key, symbol):
                self.record_trade(
                    symbol=symbol,
                    side="BUY",
                    shares=broker_qty,
                    price=entry_price,
                    reason=f"RECOVERED_{Config.BROKER}_POSITION",
                    time=row["time"],
                    setup=setup,
                    trade_day=row["time_et"].date(),
                )
            if should_alert_recovered_entry:
                self.alerts.trade_entry(
                    symbol=symbol,
                    shares=broker_qty,
                    price=entry_price,
                    stop=None,
                    time=row["time"],
                    target=None,
                    target_1=None,
                    confidence=100,
                    setup=f"{setup}_RECOVERED_FILL",
                    adx=row.get("adx", 0),
                    volume_ratio=row["volume"] / row["volume_ma"] if row.get("volume_ma") else None,
                )
                self.mark_entry_alert_sent(trade_day_key, symbol)
            local_position = self.positions.get(symbol)

        # =========================
        # EXIT: indicator sell signal or missed-sell recovery
        # =========================
        if broker_qty > 0 and local_position is not None:
            entry_price = float(local_position["entry_price"])

            trail1 = row.get("most_trail1")
            trail2 = row.get("most_trail2")
            most_is_bearish = (
                trail1 is not None
                and trail2 is not None
                and not pd.isna(trail1)
                and not pd.isna(trail2)
                and float(trail1) < float(trail2)
            )

            if row.get("signal") == "SELL" or most_is_bearish:
                exit_price = float(row["close"])
                reason = row.get("reason", "MOST_SIGNAL_EXIT")
                if row.get("signal") != "SELL":
                    reason = "MOST recovery exit: Trail1 below Trail2"

                trail_text = ""
                if trail1 is not None and trail2 is not None and not pd.isna(trail1) and not pd.isna(trail2):
                    trail_text = f" | trail1={float(trail1):.2f} | trail2={float(trail2):.2f}"

                logger.info(
                    f"{symbol}: exit hit | reason={reason} | "
                    f"close={exit_price:.2f}{trail_text}"
                )

                pending_sell_qty = 0
                get_pending_sell_qty = getattr(
                    self.broker,
                    "get_position_pending_sell_qty",
                    None,
                )
                if get_pending_sell_qty is not None:
                    pending_sell_qty = get_pending_sell_qty(symbol)
                if pending_sell_qty >= broker_qty:
                    message = (
                        f"{symbol}: exit already pending at Robinhood; "
                        f"{pending_sell_qty} share(s) held for sell"
                    )
                    logger.warning(message)
                    if not local_position.get("pending_exit_alert_sent"):
                        self.alerts.agent_status("PENDING_EXIT", message)
                        local_position["pending_exit_alert_sent"] = True
                        self.save_state()
                    return

                self.exit_position(
                    symbol=symbol,
                    shares=broker_qty,
                    entry_price=entry_price,
                    exit_price=exit_price,
                    reason=reason,
                    time=row["time"],
                )
                return

            logger.info(
                f"{symbol}: holding | close={row['close']:.2f} | "
                f"entry={local_position['entry_price']:.2f}"
            )
            return

        # =========================
        # ENTRY
        # =========================
        if broker_qty > 0:
            return

        if row["signal"] != "BUY":
            return

        if self.required_regime is not None and today_regime != self.required_regime:
            logger.info(f"{symbol}: BUY skipped — regime={today_regime}")
            return

        if (
            self.max_trades_per_day
            and self.entry_counts[trade_day_key] >= self.max_trades_per_day
        ):
            logger.info(
                f"{symbol}: BUY skipped — max daily trades reached "
                f"({self.max_trades_per_day})"
            )
            return

        price = row["close"]
        orders_enabled = getattr(self.broker, "orders_enabled", lambda: True)
        shares = self.calculate_entry_shares(
            symbol,
            price,
            enforce_buying_power=orders_enabled(),
        )

        if shares <= 0:
            logger.warning(f"{symbol}: BUY skipped — shares <= 0")
            if not orders_enabled() and not self.entry_alert_sent(trade_day_key, symbol):
                setup = row.get("setup") or self.default_setup
                self.alerts.trade_entry(
                    symbol=symbol,
                    shares=0,
                    price=price,
                    stop=None,
                    time=row["time"],
                    target=None,
                    target_1=None,
                    confidence=100,
                    setup=setup,
                    adx=row.get("adx", 0),
                    volume_ratio=row["volume"] / row["volume_ma"] if row.get("volume_ma") else None,
                )
                self.mark_entry_alert_sent(trade_day_key, symbol)
                self.alerts.agent_status(
                    "ALERT_ONLY",
                    f"{symbol}: signal sent; broker orders are disabled; shares <= 0",
                )
            return

        logger.info(
            f"{symbol}: BUY | shares={shares} | price={price:.2f} | "
            f"exit=indicator_sell_signal | setup={row.get('setup', 'MOST_CROSSOVER')}"
        )
        setup = row.get("setup") or self.default_setup
        if not self.entry_alert_sent(trade_day_key, symbol):
            self.alerts.trade_entry(
                symbol=symbol,
                shares=shares,
                price=price,
                stop=None,
                time=row["time"],
                target=None,
                target_1=None,
                confidence=100,
                setup=setup,
                adx=row.get("adx", 0),
                volume_ratio=row["volume"] / row["volume_ma"] if row.get("volume_ma") else None,
            )
            self.mark_entry_alert_sent(trade_day_key, symbol)

        if not orders_enabled():
            self.alerts.agent_status(
                "ALERT_ONLY",
                f"{symbol}: signal sent; broker orders are disabled",
            )
            return

        order = self.broker.buy_market(symbol, shares)

        if order is None:
            self.alerts.agent_status("ERROR", f"{symbol}: BUY order failed after signal alert")
            return

        self.entry_counts[trade_day_key] += 1
        self.save_state()

        filled_qty = 0
        actual_entry = None
        last_order = order

        wait_for_order_fill = getattr(self.broker, "wait_for_order_fill", None)
        if wait_for_order_fill is not None:
            filled_order = wait_for_order_fill(order, timeout_seconds=30)
            if filled_order is not None:
                last_order = filled_order
                filled_qty = int(float(getattr(filled_order, "filled_qty", 0) or 0))
                filled_avg_price = getattr(filled_order, "filled_avg_price", None)
                if filled_avg_price is not None:
                    actual_entry = float(filled_avg_price)

        if filled_qty <= 0:
            filled_qty = self.broker.wait_for_position(symbol, min_qty=1, timeout_seconds=20)
        if filled_qty <= 0:
            logger.warning(
                f"{symbol}: buy submitted but not filled yet | "
                f"{self.order_status_detail(last_order)}"
            )
            return

        actual_entry = actual_entry or self.broker.get_position_avg_entry_price(symbol) or price

        self.save_position(
            symbol,
            actual_entry,
            initial_qty=filled_qty,
            setup=setup,
        )
        self.record_trade(
            symbol=symbol,
            side="BUY",
            shares=filled_qty,
            price=actual_entry,
            reason=row.get("reason", "MOST_ONLY_ENTRY"),
            time=row["time"],
            setup=setup,
            trade_day=row["time_et"].date(),
        )
        logger.info(f"{symbol}: position saved | qty={filled_qty} | entry={actual_entry:.2f}")

    @staticmethod
    def order_status_detail(order) -> str:
        order_id = getattr(order, "id", None) or "unknown"
        status = getattr(order, "status", None) or "unknown"
        filled_qty = getattr(order, "filled_qty", None)
        filled_avg_price = getattr(order, "filled_avg_price", None)

        try:
            filled_qty_text = f"{float(filled_qty or 0):g}"
        except (TypeError, ValueError):
            filled_qty_text = str(filled_qty)

        if filled_avg_price is None:
            filled_avg_price_text = "unknown"
        else:
            try:
                filled_avg_price_text = f"{float(filled_avg_price):.4f}"
            except (TypeError, ValueError):
                filled_avg_price_text = str(filled_avg_price)

        return (
            f"order_id={order_id} | status={status} | "
            f"filled_qty={filled_qty_text} | "
            f"filled_avg_price={filled_avg_price_text}"
        )
