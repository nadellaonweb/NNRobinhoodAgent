import os
import re
import time as sleep_time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from core.logger import setup_logger

load_dotenv()
logger = setup_logger()
PHOENIX_TZ = ZoneInfo("America/Phoenix")
MARKET_TZ = ZoneInfo("America/New_York")


class DiscordAlerts:
    def __init__(
        self,
        webhook_url: str | None = None,
        env_var: str = "MOST_DISCORD_WEBHOOK_URL",
        label: str | None = None,
    ):
        self.webhook_url = webhook_url or os.getenv(env_var)
        self.label = label

    def enabled(self) -> bool:
        return bool(self.webhook_url)

    def format_message(self, message: str) -> str:
        if not self.label:
            return message
        return f"**{self.label}**\n{message}"

    def format_embed(self, embed: dict) -> dict:
        if not self.label:
            return embed
        embed = dict(embed)
        title = embed.get("title", "")
        embed["title"] = f"{self.label} | {title}" if title else self.label
        return embed

    def send(self, message: str) -> bool:
        if not self.enabled():
            logger.warning("Discord webhook not configured. Alert skipped.")
            return False

        payload = {"content": self.format_message(message)}
        for attempt in range(5):
            try:
                response = requests.post(
                    self.webhook_url,
                    json=payload,
                    timeout=10
                )

                if response.status_code in [200, 204]:
                    logger.info("Discord alert sent")
                    return True

                if response.status_code == 429:
                    retry_after = self.retry_after_seconds(response)
                    logger.warning(
                        "Discord alert rate limited; "
                        f"retrying in {retry_after:.2f}s"
                    )
                    sleep_time.sleep(retry_after)
                    continue

                logger.warning(
                    f"Discord alert failed: {response.status_code} | {response.text}"
                )
                return False

            except Exception as e:
                if attempt == 4:
                    logger.exception(f"Discord alert error: {e}")
                    return False
                sleep_time.sleep(1)

        logger.warning("Discord alert failed after retries")
        return False

    def retry_after_seconds(self, response) -> float:
        try:
            retry_after = float(response.json().get("retry_after", 1))
        except Exception:
            retry_after = float(response.headers.get("Retry-After", 1) or 1)
        return max(0.5, retry_after)

    def send_embed(self, embed: dict) -> bool:
        if not self.enabled():
            logger.warning("Discord webhook not configured. Alert skipped.")
            return False

        try:
            response = requests.post(
                self.webhook_url,
                json={"embeds": [self.format_embed(embed)]},
                timeout=10,
            )

            if response.status_code not in [200, 204]:
                logger.warning(f"Discord embed failed: {response.status_code} | {response.text}")
                return False
            else:
                logger.info("Discord embed sent")
                return True

        except Exception as e:
            logger.exception(f"Discord embed error: {e}")
            return False

    def footer_text(self, time=None) -> str:
        now_phoenix = datetime.now(PHOENIX_TZ).strftime("%H:%M Phoenix (UTC-7)")
        return f"Nagas Trade Assistant • {now_phoenix}"

    def money(self, value: float) -> str:
        return f"${float(value):.2f}"

    def parse_alert_time(self, time=None) -> datetime:
        if time is None:
            return datetime.now(PHOENIX_TZ)

        if isinstance(time, datetime):
            parsed = time
        else:
            value = str(time).strip()
            timezone_match = re.search(r"\s+(ET|EDT|EST)$", value, flags=re.IGNORECASE)
            if timezone_match:
                value = value[: timezone_match.start()]

            parsed = None
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    parsed = datetime.strptime(value, fmt)
                    break
                except ValueError:
                    pass
            if parsed is None:
                try:
                    parsed = datetime.fromisoformat(value)
                except ValueError:
                    return datetime.now(PHOENIX_TZ)

        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=MARKET_TZ)
        return parsed.astimezone(PHOENIX_TZ)

    def time_with_timezone(self, time=None) -> str:
        return self.parse_alert_time(time).strftime("%Y-%m-%d %H:%M:%S Phoenix (UTC-7)")

    def trade_entry(
        self,
        symbol,
        shares,
        price,
        stop,
        time,
        target=None,
        target_1=None,
        confidence=100,
        setup="NORMAL_BREAKOUT",
        adx=None,
        volume_ratio=None,
    ):
        target_1 = target_1 if target_1 is not None else target
        price = float(price)
        has_stop = stop is not None and float(stop) > 0
        stop = float(stop) if has_stop else None
        stop_pct = ((stop - price) / price) * 100 if has_stop else None
        risk = price - stop if has_stop else 0
        amount = float(shares) * price
        has_targets = (
            target is not None
            and target_1 is not None
            and float(target) > 0
            and float(target_1) > 0
        )

        if has_targets:
            target_1 = float(target_1)
            target = float(target)
            reward = target - price
            rr_ratio = round(reward / risk, 2) if risk > 0 else 0
            target_line = f"Target1: {self.money(target_1)}    Target2: {self.money(target)}"
            rr_line = f"R/R: 1:{rr_ratio}          Shares: {int(shares)} (~{self.money(amount)})"
        else:
            target_line = "Target1: n/a       Target2: n/a"
            rr_line = f"Exit: indicator sell signal    Shares: {int(shares)} (~{self.money(amount)})"

        indicator_parts = []
        if adx is not None:
            indicator_parts.append(f"ADX: {float(adx):.1f}")
        if volume_ratio is not None:
            indicator_parts.append(f"Vol: {float(volume_ratio):.1f}x")

        indicator_line = " | ".join(indicator_parts) if indicator_parts else "Indicators: n/a"

        self.send(
            "```text\n"
            f"🚨 BREAKOUT SIGNAL - {symbol}\n"
            f"📍 Setup: {setup}\n"
            "\n"
            f"Entry:   {self.money(price)}    Stop:   "
            f"{self.money(stop) + f' ({stop_pct:+.1f}%)' if has_stop else 'n/a'}\n"
            f"{target_line}\n"
            f"{rr_line}\n"
            "\n"
            f"{indicator_line}\n"
            f"{self.footer_text(time)}\n"
            "```"
        )

    def trade_exit(self, symbol, shares, entry, exit_price, pnl, reason, time):
        self.send(
            "```text\n"
            f"SELL SIGNAL - {symbol}\n"
            f"Reason: {reason}\n"
            f"Shares: {int(shares)}\n"
            f"Entry: {self.money(entry)}\n"
            f"Exit:  {self.money(exit_price)}\n"
            f"PnL:   {self.money(pnl)}\n"
            f"{self.footer_text(time)}\n"
            "```"
        )
        self.order_action(
            action="SELL",
            symbol=symbol,
            shares=shares,
            price=exit_price,
            amount=float(shares) * float(exit_price),
            reason=f"{reason} | PnL {self.money(pnl)}",
            time=time,
            color=0x2ecc71 if pnl > 0 else 0xe74c3c,
        )

    def order_action(
        self,
        action: str,
        symbol: str,
        shares: int,
        price: float,
        amount: float,
        reason: str,
        time=None,
        color: int = 0x2ecc71,
    ):
        if action.upper() == "BUY":
            logger.warning("BUY order_action alert skipped. trade_entry owns entry alerts.")
            return

        icon = "✅"
        self.send_embed({
            "title": f"{icon} {action.upper()} - {symbol}",
            "color": color,
            "fields": [
                {
                    "name": "💼 Action",
                    "value": f"**{action.upper()}**",
                    "inline": True,
                },
                {
                    "name": "📈 Ticker",
                    "value": f"**{symbol}**",
                    "inline": True,
                },
                {
                    "name": "💵 Amount",
                    "value": f"**{self.money(amount)}**",
                    "inline": True,
                },
                {
                    "name": "💲 Price",
                    "value": f"**{self.money(price)}**",
                    "inline": True,
                },
                {
                    "name": "📋 Shares",
                    "value": f"**{int(shares)}**",
                    "inline": True,
                },
                {
                    "name": "📝 Reason",
                    "value": f"**{reason}**",
                    "inline": True,
                },
            ],
            "footer": {"text": self.footer_text(time)},
        })

    def regime_update(self, regime: str, active_symbols: list):
        symbols = ", ".join(active_symbols) if active_symbols else "NONE"

        self.send(
            "**REGIME ROUTER UPDATE**\n"
            f"Regime: `{regime}`\n"
            f"Active Symbols: `{symbols}`"
        )

    def backtest_summary(self, summary: dict):
        self.send(
            "**BACKTEST SUMMARY**\n"
            f"Ending Cash: `${summary['ending_cash']}`\n"
            f"Total PnL: `${summary['total_pnl']}`\n"
            f"Trade Ideas: `{summary['trade_ideas']}`\n"
            f"Idea Win Rate: `{summary['idea_win_rate']}%`\n"
            f"Profit Factor: `{summary['profit_factor']}`\n"
            f"Max Drawdown: `${summary['max_drawdown']}`"
        )

    def agent_status(self, status: str, detail: str = ""):
        message = (
            "**AGENT STATUS**\n"
            f"Status: `{status}`"
        )
        if detail:
            message += f"\nDetail: `{detail}`"
        self.send(message)

    def ripster_ema_cloud_alert(
        self,
        symbol: str,
        signal: str,
        price: float,
        time,
        cloud: str,
        short_ma: float,
        long_ma: float,
        reason: str,
    ):
        return self.send(
            "```text\n"
            f"RIPSTER EMA CLOUD ALERT - {symbol}\n"
            f"Signal: {signal.upper()}\n"
            f"Cloud:  {cloud}\n"
            f"Price:  {self.money(price)}\n"
            f"Short:  {self.money(short_ma)}\n"
            f"Long:   {self.money(long_ma)}\n"
            f"Reason: {reason}\n"
            f"Time:   {self.time_with_timezone(time)}\n"
            f"{self.footer_text(time)}\n"
            "```"
        )

    def ripster_long_position_alert(
        self,
        symbol: str,
        side: str,
        price: float,
        time,
        condition: str,
    ):
        action = "OPEN" if side.upper() == "BUY" else "CLOSE"
        color = 0x2ecc71 if action == "OPEN" else 0x3498db
        return self.ripster_position_embed(
            action=action,
            position="LONG",
            symbol=symbol,
            price=price,
            time=time,
            reason=condition,
            color=color,
        )

    def ripster_short_position_alert(
        self,
        symbol: str,
        side: str,
        price: float,
        time,
        condition: str,
    ):
        action = "OPEN" if side.upper() == "SELL" else "CLOSE"
        color = 0xe74c3c if action == "OPEN" else 0x3498db
        return self.ripster_position_embed(
            action=action,
            position="SHORT",
            symbol=symbol,
            price=price,
            time=time,
            reason=condition,
            color=color,
        )

    def ripster_position_embed(
        self,
        action: str,
        position: str,
        symbol: str,
        price: float,
        time,
        reason: str,
        color: int,
    ):
        action_text = f"{action} {position}"
        return self.send_embed({
            "title": f"{action_text} - {symbol}",
            "color": color,
            "fields": [
                {
                    "name": "Action",
                    "value": f"**{action}** **{position}** Position",
                    "inline": False,
                },
                {
                    "name": "Ticker",
                    "value": f"**{symbol}**",
                    "inline": True,
                },
                {
                    "name": "Price",
                    "value": f"**{self.money(price)}**",
                    "inline": True,
                },
                {
                    "name": "Time",
                    "value": self.time_with_timezone(time),
                    "inline": False,
                },
                {
                    "name": "Reason",
                    "value": reason,
                    "inline": False,
                },
            ],
            "footer": {"text": self.footer_text(time)},
        })

    def eod_summary(self, summary: dict):
        positions = summary.get("positions") or []
        trades = summary.get("trades") or []

        if positions:
            position_lines = "\n".join(
                f"- `{position['symbol']}` qty `{position['qty']}`"
                for position in positions
            )
        else:
            position_lines = "No open positions"

        if trades:
            trade_lines = "\n".join(
                f"- `{trade['symbol']}` `{trade['side']}` qty `{trade['shares']}` "
                f"@ `${trade['price']}` | `{trade['reason']}` | "
                f"PnL `${trade.get('pnl', 0)}`"
                for trade in trades[-12:]
            )
        else:
            trade_lines = "No completed trades today"

        self.send(
            "**EOD SUMMARY**\n"
            f"Mode: `{summary['mode']}`\n"
            f"Regime: `{summary.get('regime', 'UNKNOWN')}`\n"
            f"Date: `{summary.get('date', 'UNKNOWN')}`\n"
            f"Trades Today: `{summary['trade_count']}`\n"
            f"Wins: `{summary['wins']}` | Losses: `{summary['losses']}`\n"
            f"Realized PnL: `${summary['realized_pnl']}`\n"
            f"Cash: `${summary['cash']}`\n"
            f"Buying Power: `${summary['buying_power']}`\n"
            f"Today's Trades:\n{trade_lines}\n"
            f"Open Positions:\n{position_lines}"
        )

    def most_daily_report(self, summary: dict):
        positions = summary.get("positions") or []
        trades = summary.get("trades") or []

        if positions:
            position_rows = [
                "Ticker  QTY   Avg Entry   Current Price   Cost Basis   Total P/L",
            ]
            for position in positions:
                position_rows.append(
                    f"{position['symbol']:<6}  "
                    f"{int(position['qty']):>3}   "
                    f"{self.money(position.get('avg_entry', 0)):>9}   "
                    f"{self.money(position.get('current_price', 0)):>13}   "
                    f"{self.money(position.get('cost_basis', 0)):>10}   "
                    f"{self.money(position.get('total_pl', 0)):>9}"
                )
            position_lines = "```text\n" + "\n".join(position_rows) + "\n```"
        else:
            position_lines = "No open MOST-only positions"

        if trades:
            trade_lines = "\n".join(
                f"- `{trade['symbol']}` `{trade['side']}` qty `{trade['shares']}` "
                f"@ `{self.money(trade['price'])}` | amount "
                f"`{self.money(trade.get('amount', 0))}` | PnL "
                f"`{self.money(trade.get('pnl', 0))}`"
                for trade in trades[-12:]
            )
        else:
            trade_lines = "No MOST-only trades today"

        self.send(
            "**MOST-ONLY DAILY REPORT**\n"
            f"Date: `{summary.get('date', 'UNKNOWN')}`\n"
            f"Mode: `{summary.get('mode', 'UNKNOWN')}`\n"
            f"Total Trades: `{summary.get('total_trades', 0)}` "
            f"(BUY `{summary.get('buy_trades', 0)}` / SELL `{summary.get('sell_trades', 0)}`)\n"
            f"Total Investment: `{self.money(summary.get('total_investment', 0))}`\n"
            f"Total Profit: `{self.money(summary.get('total_profit', 0))}`\n"
            f"Total Loss: `{self.money(summary.get('total_loss', 0))}`\n"
            f"Net Realized PnL: `{self.money(summary.get('realized_pnl', 0))}`\n"
            f"Today's Trades:\n{trade_lines}\n"
            f"Open Positions:\n{position_lines}"
        )

    def most_weekly_report(self, summary: dict):
        symbols = summary.get("symbols") or []
        trades = summary.get("trades") or []

        if symbols:
            symbol_rows = [
                "Ticker  Buys  Sells  Bought  Sold   Investment   Realized P/L",
            ]
            for row in symbols:
                symbol_rows.append(
                    f"{row['symbol']:<6}  "
                    f"{int(row.get('buys', 0)):>4}  "
                    f"{int(row.get('sells', 0)):>5}  "
                    f"{int(row.get('shares_bought', 0)):>6}  "
                    f"{int(row.get('shares_sold', 0)):>4}   "
                    f"{self.money(row.get('investment', 0)):>10}   "
                    f"{self.money(row.get('realized_pnl', 0)):>12}"
                )
            symbol_lines = "```text\n" + "\n".join(symbol_rows) + "\n```"
        else:
            symbol_lines = "No MOST-only trades this week"

        if trades:
            trade_lines = "\n".join(
                f"- `{trade['trade_day']}` `{trade['symbol']}` `{trade['side']}` "
                f"qty `{trade['shares']}` @ `{self.money(trade['price'])}` | PnL "
                f"`{self.money(trade.get('pnl', 0))}`"
                for trade in trades[-15:]
            )
        else:
            trade_lines = "No MOST-only trades this week"

        self.send(
            "**MOST-ONLY WEEKLY REPORT**\n"
            f"Week: `{summary.get('week_start', 'UNKNOWN')}` to "
            f"`{summary.get('week_end', 'UNKNOWN')}`\n"
            f"Mode: `{summary.get('mode', 'UNKNOWN')}`\n"
            f"Total Trades: `{summary.get('total_trades', 0)}` "
            f"(BUY `{summary.get('buy_trades', 0)}` / SELL `{summary.get('sell_trades', 0)}`)\n"
            f"Wins/Losses: `{summary.get('wins', 0)}` / `{summary.get('losses', 0)}`\n"
            f"Total Investment: `{self.money(summary.get('total_investment', 0))}`\n"
            f"Total Profit: `{self.money(summary.get('total_profit', 0))}`\n"
            f"Total Loss: `{self.money(summary.get('total_loss', 0))}`\n"
            f"Net Realized PnL: `{self.money(summary.get('realized_pnl', 0))}`\n"
            f"By Ticker:\n{symbol_lines}\n"
            f"Recent Trades:\n{trade_lines}"
        )
