"""Discord notifications for simulated fills only, with a durable retry queue."""
from datetime import datetime, timezone
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlparse

import pandas as pd
import requests

CHANNEL_ID = '1537252054840381492'
GUILD_ID = '1498146817794113687'
ENV_KEY = 'SLINGSHOT_DISCORD_WEBHOOK_URL'


class PaperDiscordWebhook:
    def __init__(self, webhook_url):
        self.url = webhook_url
        self.verified = False

    def verify(self):
        parsed = urlparse(self.url)
        if parsed.scheme != 'https' or parsed.hostname != 'discord.com' or not parsed.path.startswith('/api/webhooks/'):
            raise ValueError('Invalid SlingShot Discord webhook URL')
        try:
            response = requests.get(self.url, timeout=10, allow_redirects=False)
            info = response.json() if response.status_code == 200 else {}
        except Exception:
            raise RuntimeError('Could not verify SlingShot Discord destination') from None
        if info.get('channel_id') != CHANNEL_ID or info.get('guild_id') != GUILD_ID:
            raise RuntimeError('SlingShot webhook does not match the authorized Discord channel')
        self.verified = True

    def send(self, content):
        if not self.verified:
            self.verify()
        try:
            response = requests.post(self.url, json={'content': content, 'allowed_mentions': {'parse': []}},
                                     timeout=10, allow_redirects=False)
        except requests.RequestException:
            return False
        return response.status_code in (200, 204)


def read_csv_artifact(value):
    if not value or not value.strip():
        return pd.DataFrame()
    return pd.read_csv(StringIO(value))


class SlingShotPaperAlerts:
    def __init__(self, state_dir, sender, *, enabled_at=None):
        self.directory = Path(state_dir)
        self.path = self.directory / 'discord.sqlite3'
        self.sender = sender
        self.directory.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS outbox (id TEXT PRIMARY KEY, content TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0)')
            db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',
                       ('enabled_at', str(enabled_at or datetime.now(timezone.utc).isoformat())))
            self.enabled_at = pd.Timestamp(db.execute("SELECT value FROM settings WHERE key='enabled_at'").fetchone()[0])

    @classmethod
    def from_environment(cls, state_dir):
        from dotenv import load_dotenv
        load_dotenv()
        url = os.getenv(ENV_KEY)
        return cls(state_dir, PaperDiscordWebhook(url)) if url else None

    @staticmethod
    def message(side, timestamp, shares, price, *, pnl=None, reason=None, session='regular_hours'):
        local = pd.Timestamp(timestamp).tz_convert('America/Phoenix').strftime('%Y-%m-%d %H:%M Phoenix')
        session_label = 'All-day hours (24/5)' if session == 'all_day_hours' else 'Regular session'
        text = (f'**SlingShot PAPER — simulated {side}**\nSOXL | 15-minute | {session_label}\n'
                f'{shares} shares @ ${price:.4f}\nSimulated fill: {local}')
        if pnl is not None:
            text += f'\nRealized paper P/L: ${pnl:+.2f} | Exit: {reason}'
        return text + '\nNo real order placed. Next-bar-open model; fill reported after the candle closes.'

    def dispatch(self):
        source = self.directory / 'paper.sqlite3'
        if not source.exists():
            return {'sent': 0, 'pending': 0}
        # Read a consistent committed paper snapshot; never modify its state.
        with sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro', uri=True) as db:
            db.execute('BEGIN')
            item = db.execute("SELECT value FROM meta WHERE key='summary'").fetchone()
            trades_item = db.execute("SELECT value FROM artifacts WHERE name='trades'").fetchone()
        if not item:
            return {'sent': 0, 'pending': 0}
        summary = json.loads(item[0])
        if summary.get('mode') != 'PAPER' or summary.get('symbol') != 'SOXL':
            raise ValueError('Only SOXL paper snapshots can generate these alerts')
        trades = read_csv_artifact(trades_item[0] if trades_item else '')
        events = []
        for trade in trades.to_dict('records'):
            events.append(('BUY', trade['entry_time'], int(trade['shares']), float(trade['entry_price']), None, None))
            events.append(('SELL', trade['exit_time'], int(trade['shares']), float(trade['exit_price']), float(trade['pnl']), trade['reason']))
        position = summary.get('open_position')
        if position:
            events.append(('BUY', position['entry_time'], int(position['shares']), float(position['entry_price']), None, None))
        events.sort(key=lambda event: (pd.Timestamp(event[1]), 0 if event[0] == 'BUY' else 1))
        with sqlite3.connect(self.path) as db:
            for side, timestamp, shares, price, pnl, reason in events:
                if pd.Timestamp(timestamp) < self.enabled_at:
                    continue
                event_id = f'{pd.Timestamp(timestamp).tz_convert("UTC").isoformat()}:{side}'
                db.execute('INSERT OR IGNORE INTO outbox(id,content) VALUES (?,?)',
                           (event_id, self.message(side, timestamp, shares, price, pnl=pnl, reason=reason, session=summary.get('session', 'regular_hours'))))
        sent = 0
        with sqlite3.connect(self.path) as db:
            queued = db.execute('SELECT id,content FROM outbox WHERE sent=0 ORDER BY id').fetchall()
        for event_id, content in queued:
            if not self.sender.send(content):
                break  # Retry next poll; preserve chronological order.
            with sqlite3.connect(self.path) as db:
                db.execute('UPDATE outbox SET sent=1 WHERE id=?', (event_id,))
            sent += 1
        with sqlite3.connect(self.path) as db:
            pending = db.execute('SELECT COUNT(*) FROM outbox WHERE sent=0').fetchone()[0]
        return {'sent': sent, 'pending': pending}
