import json
import sqlite3

import pandas as pd
import pytest

from agent.slingshot_paper_agent import SlingShotPaperAgent, READY, exclusive_session
from run_slingshot_paper import HistoricalDataOnlyClient, fetch_paper_bars


def bars():
    prices = [100., 100., 100., 110., 120.]
    return pd.DataFrame(dict(time=pd.date_range('2026-09-08T13:30Z', periods=5, freq='15min'),
                             open=prices, high=[p+1 for p in prices], low=[p-1 for p in prices],
                             close=prices, volume=100.))


def stub_indicators(frame):
    frame = frame.copy()
    for col in READY:
        frame[col] = 50.
    defaults = dict(pass2=True, pass6=True, macd=1., macd_sig=0., rsi30=60., rsi_sig30=50.,
                    sentiment=60., sideways_pass=True, late_green_skip=False, upper_sling=99.,
                    rsi_bull2=False, ursi_bull2=False, ursi30=60., ursi_sig30=50.,
                    extreme_bear=False, range_pos=.5, high_pctb2=.6, close_pctb2=.6,
                    close_pctb6=.6, prior_min2=.3, ema5=99.)
    for key, value in defaults.items():
        frame[key] = value
    mask = frame.time >= pd.Timestamp('2026-09-08T14:15Z')
    frame.loc[mask, 'sentiment'] = 40.
    frame.loc[mask, 'rsi30'] = 40.
    return frame


def agent_at(path, monkeypatch):
    agent = SlingShotPaperAgent(path, slippage_bps=0., source='offline_csv')
    monkeypatch.setattr(agent.strategy, 'calculate_indicators', stub_indicators)
    return agent


def test_bootstrap_flat_restart_and_duplicate_polls(tmp_path, monkeypatch):
    agent = agent_at(tmp_path, monkeypatch)
    initial = agent.update(bars(), as_of='2026-09-08T14:00Z')
    assert initial['status'] == 'INITIALIZED_FLAT'
    assert initial['history_bars'] == 2
    assert initial['final_equity'] == 10000
    assert initial['paper_bars'] == 0
    first = agent.update(bars(), as_of='2026-09-08T14:15Z')
    assert first['unfilled_final_bar_signals'] == [('BUY', 'SLINGSHOT_ENTRY')]
    assert first['open_position'] is None
    restarted = agent_at(tmp_path, monkeypatch)
    final = restarted.update(bars(), as_of='2026-09-08T14:45Z')
    assert final['closed_trades'] == 1
    assert final['final_equity'] == 10900
    duplicate = restarted.update(bars(), as_of='2026-09-08T14:46Z')
    assert duplicate['status'] == 'NO_NEW_COMPLETED_BAR'
    assert duplicate['closed_trades'] == 1
    assert len(pd.read_csv(tmp_path / 'trades.csv')) == 1
    with sqlite3.connect(agent.path) as db:
        assert db.execute('SELECT COUNT(*) FROM bars').fetchone()[0] == 5


def test_midbar_start_does_not_retroactively_enter(tmp_path, monkeypatch):
    agent = agent_at(tmp_path, monkeypatch)
    result = agent.update(bars(), as_of='2026-09-08T14:07Z')
    assert result['paper_start'] == '2026-09-08T14:15:00+00:00'
    result = agent.update(bars(), as_of='2026-09-08T14:45Z')
    assert result['final_equity'] == 10000
    assert result['closed_trades'] == 0


def test_failure_rolls_back_new_bars_and_summary(tmp_path, monkeypatch):
    agent = agent_at(tmp_path, monkeypatch)
    agent.update(bars(), as_of='2026-09-08T14:00Z')
    before = (tmp_path / 'summary.json').read_text()
    def fail(_):
        raise RuntimeError('indicator failure')
    monkeypatch.setattr(agent.strategy, 'calculate_indicators', fail)
    with pytest.raises(RuntimeError):
        agent.update(bars(), as_of='2026-09-08T14:45Z')
    assert agent.last_bar_time() == pd.Timestamp('2026-09-08T13:45Z')
    assert (tmp_path / 'summary.json').read_text() == before


def test_settings_mismatch_does_not_change_balance(tmp_path, monkeypatch):
    agent = agent_at(tmp_path, monkeypatch)
    agent.update(bars(), as_of='2026-09-08T14:00Z')
    other = SlingShotPaperAgent(tmp_path, slippage_bps=5., source='offline_csv')
    with pytest.raises(ValueError, match='changed'):
        other.update(bars(), as_of='2026-09-08T14:45Z')
    assert json.loads((tmp_path/'summary.json').read_text())['final_equity'] == 10000


def test_immutable_completed_history(tmp_path, monkeypatch):
    agent = agent_at(tmp_path, monkeypatch)
    agent.update(bars(), as_of='2026-09-08T14:00Z')
    revised = bars(); revised.loc[0, ['open','high','low','close']] = [200,201,199,200]
    agent.update(revised, as_of='2026-09-08T14:45Z')
    with sqlite3.connect(agent.path) as db:
        assert db.execute('SELECT close FROM bars ORDER BY time LIMIT 1').fetchone()[0] == 100


def test_exclusive_lock(tmp_path):
    with exclusive_session(tmp_path):
        with pytest.raises(RuntimeError, match='Another'):
            with exclusive_session(tmp_path):
                pass
    with exclusive_session(tmp_path):
        pass


def test_data_client_rejects_order_and_wrong_symbol():
    class Client:
        def call_tool(self, name, arguments):
            return name
    client = HistoricalDataOnlyClient(Client())
    assert client.call_tool('get_equity_historicals', dict(symbols=['SOXL'], bounds='regular')) == 'get_equity_historicals'
    for name, arguments in [('place_order', {}), ('get_equity_historicals', dict(symbols=['TSLL'], bounds='regular'))]:
        with pytest.raises(PermissionError):
            client.call_tool(name, arguments)


def test_aggregator_requires_three_completed_source_candles(monkeypatch):
    from data.data_fetcher import DataFetcher
    raw = bars().iloc[:5].copy()
    raw['time'] = pd.date_range('2026-09-08T13:30Z', periods=5, freq='5min')
    monkeypatch.setattr(DataFetcher, 'fetch_bars', lambda *args, **kwargs: raw)
    result = fetch_paper_bars(pd.Timestamp('2026-09-08T13:30Z'), pd.Timestamp('2026-09-08T14:00Z'))
    assert len(result) == 1
    assert result.time.iloc[0] == pd.Timestamp('2026-09-08T13:30Z')


def test_warmup_failure_leaves_no_history(tmp_path):
    agent = SlingShotPaperAgent(tmp_path)
    with pytest.raises(ValueError, match='warmup'):
        agent.update(bars(), as_of='2026-09-08T14:45Z')
    assert agent.last_bar_time() is None


def test_missing_intraday_bar_retries_without_advancing(tmp_path, monkeypatch):
    agent = agent_at(tmp_path, monkeypatch)
    agent.update(bars(), as_of='2026-09-08T14:00Z')
    incomplete = bars().drop(index=2)
    with pytest.raises(ValueError, match='Missing intraday'):
        agent.update(incomplete, as_of='2026-09-08T14:45Z')
    assert agent.last_bar_time() == pd.Timestamp('2026-09-08T13:45Z')
    result = agent.update(bars(), as_of='2026-09-08T14:45Z')
    assert result['closed_trades'] == 1


def test_all_day_week_boundary_and_completed_candles():
    from agent.slingshot_paper_agent import confirmed_session_bars
    times = pd.to_datetime(['2026-12-04T19:45:00-05:00','2026-12-04T20:00:00-05:00',
                            '2026-12-05T12:00:00-05:00','2026-12-06T19:45:00-05:00',
                            '2026-12-06T20:00:00-05:00','2026-12-07T02:00:00-05:00',
                            '2026-12-07T02:15:00-05:00'],utc=True)
    frame=pd.DataFrame(dict(time=times,open=100.,high=101.,low=99.,close=100.,volume=1.))
    result=confirmed_session_bars(frame,'2026-12-07T02:20:00-05:00','all_day_hours')
    assert result.time.tolist()==[times[0],times[4],times[5]]


def test_all_day_bucket_anchor_across_midnight_and_dst():
    from agent.slingshot_paper_agent import add_session_buckets
    times=pd.to_datetime(['2026-11-01T20:00:00-05:00','2026-11-02T00:00:00-05:00',
                          '2026-11-02T02:00:00-05:00'],utc=True)
    result=add_session_buckets(pd.DataFrame({'time':times}),'all_day_hours')
    assert result.htf_6h_bucket.iloc[0]==result.htf_6h_bucket.iloc[1]
    assert result.htf_6h_bucket.iloc[2]==times[2]
    assert result.htf_2h_bucket.iloc[1]==times[1]


def test_all_day_fetch_selects_24_5(monkeypatch):
    from data.data_fetcher import DataFetcher
    seen={}
    def fetch(self,*args,**kwargs):
        seen.update(kwargs)
        return pd.DataFrame()
    monkeypatch.setattr(DataFetcher,'fetch_bars',fetch)
    fetch_paper_bars(pd.Timestamp('2026-12-01T00:00Z'),pd.Timestamp('2026-12-02T00:00Z'),'all_day_hours')
    assert seen['bounds']=='24_5'
    class Client:
        def call_tool(self,*args): return 'ok'
    client=HistoricalDataOnlyClient(Client(),bounds='24_5')
    assert client.call_tool('get_equity_historicals',dict(symbols=['SOXL'],bounds='24_5'))=='ok'
    with pytest.raises(PermissionError):
        client.call_tool('get_equity_historicals',dict(symbols=['SOXL'],bounds='regular'))


def test_all_day_accepts_sparse_overnight_bars(tmp_path,monkeypatch):
    agent=SlingShotPaperAgent(tmp_path,market_hours='all_day_hours',source='offline_csv')
    monkeypatch.setattr(agent.strategy,'calculate_indicators',stub_indicators)
    frame=bars().iloc[:3].copy()
    frame['time']=pd.to_datetime(['2026-09-08T00:00Z','2026-09-08T00:15Z','2026-09-08T01:00Z'])
    result=agent.update(frame,as_of='2026-09-08T01:15Z')
    assert result['session']=='all_day_hours'
    assert result['history_bars']==3
    assert result['data_gap_count']==1
