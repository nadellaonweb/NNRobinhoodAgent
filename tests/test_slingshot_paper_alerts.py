import json
import sqlite3
from unittest.mock import Mock

import pandas as pd
import pytest

from alerts.slingshot_paper_alerts import PaperDiscordWebhook, SlingShotPaperAlerts, CHANNEL_ID, GUILD_ID


def snapshot(directory, trades, position=None):
    with sqlite3.connect(directory/'paper.sqlite3') as db:
        db.execute('CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS artifacts(name TEXT PRIMARY KEY,value TEXT)')
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('summary',json.dumps(dict(mode='PAPER',symbol='SOXL',open_position=position))))
        db.execute('INSERT OR REPLACE INTO artifacts VALUES (?,?)', ('trades',pd.DataFrame(trades).to_csv(index=False)))


def trade():
    return dict(entry_time='2026-12-03T15:00Z',exit_time='2026-12-03T15:30Z',shares=10,entry_price=40.,exit_price=42.,pnl=20.,reason='NORMAL')


def test_open_entry_not_duplicated_when_position_closes(tmp_path):
    sender=Mock();sender.send.return_value=True
    notifier=SlingShotPaperAlerts(tmp_path,sender,enabled_at='2026-12-03T14:00Z')
    t=trade()
    snapshot(tmp_path,[],dict(entry_time=t['entry_time'],entry_price=40.,shares=10))
    assert notifier.dispatch()==dict(sent=1,pending=0)
    snapshot(tmp_path,[t])
    assert notifier.dispatch()==dict(sent=1,pending=0)
    restarted=SlingShotPaperAlerts(tmp_path,sender)
    assert restarted.dispatch()==dict(sent=0,pending=0)
    assert sender.send.call_count==2
    assert 'PAPER' in sender.send.call_args_list[0].args[0]
    assert 'No real order placed' in sender.send.call_args_list[1].args[0]


def test_no_historical_alert_replay(tmp_path):
    sender=Mock()
    notifier=SlingShotPaperAlerts(tmp_path,sender,enabled_at='2026-12-04T00:00Z')
    snapshot(tmp_path,[trade()])
    assert notifier.dispatch()==dict(sent=0,pending=0)
    sender.send.assert_not_called()


def test_failed_delivery_retries_in_order(tmp_path):
    sender=Mock();sender.send.return_value=False
    notifier=SlingShotPaperAlerts(tmp_path,sender,enabled_at='2026-12-03T14:00Z')
    snapshot(tmp_path,[trade()])
    assert notifier.dispatch()==dict(sent=0,pending=2)
    sender.send.return_value=True
    assert notifier.dispatch()==dict(sent=2,pending=0)
    assert 'simulated BUY' in sender.send.call_args_list[-2].args[0]
    assert 'simulated SELL' in sender.send.call_args_list[-1].args[0]


def test_wrong_channel_cannot_send(monkeypatch):
    get=Mock(return_value=Mock(status_code=200,json=lambda:dict(channel_id='wrong',guild_id=GUILD_ID)))
    post=Mock()
    monkeypatch.setattr('alerts.slingshot_paper_alerts.requests.get',get)
    monkeypatch.setattr('alerts.slingshot_paper_alerts.requests.post',post)
    with pytest.raises(RuntimeError,match='authorized'):
        PaperDiscordWebhook('https://discord.com/api/webhooks/test/fake').send('test')
    post.assert_not_called()


def test_correct_channel_test_message_and_no_mentions(monkeypatch):
    get=Mock(return_value=Mock(status_code=200,json=lambda:dict(channel_id=CHANNEL_ID,guild_id=GUILD_ID)))
    post=Mock(return_value=Mock(status_code=204))
    monkeypatch.setattr('alerts.slingshot_paper_alerts.requests.get',get)
    monkeypatch.setattr('alerts.slingshot_paper_alerts.requests.post',post)
    assert PaperDiscordWebhook('https://discord.com/api/webhooks/test/fake').send('PAPER test')
    assert post.call_args.kwargs['json']['allowed_mentions']=={'parse':[]}


def test_all_day_alert_label():
    message=SlingShotPaperAlerts.message('BUY','2026-12-03T03:00Z',10,40.,session='all_day_hours')
    assert 'All-day hours (24/5)' in message
    assert 'Regular session' not in message
