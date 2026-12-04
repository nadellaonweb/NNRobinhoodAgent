import pandas as pd
import pytest
from run_slingshot_backtest import simulate
from strategy.slingshot_strategy import SlingShotStrategy,SlingShotConfig


def sample():
    return pd.DataFrame(dict(time=pd.date_range('2026-09-08T13:30:00Z',periods=3,freq='15min'),
        open=[100.,110.,120.],high=[101.,111.,121.],low=[99.,109.,119.],close=[100.,110.,120.],
        volume=[100,100,100],buy_signal=[True,False,False],sell_signal=[False,True,False],reason=['','NORMAL','']))


def test_next_open_fills_and_no_forced_exit():
    s,trades,curve=simulate(sample())
    assert trades.iloc[0].entry_price==110
    assert trades.iloc[0].exit_price==120
    assert s['final_equity']==10900
    d=sample();d['sell_signal']=False
    s,trades,curve=simulate(d)
    assert trades.empty
    assert s['open_position']['shares']==90
    assert s['final_equity']==10900


def test_dual_event_and_slippage():
    d=sample();d['sell_signal']=[True,False,False]
    s,trades,_=simulate(d,slippage_bps=5)
    assert len(trades)==1
    assert trades.iloc[0].entry_time==trades.iloc[0].exit_time
    assert trades.iloc[0].pnl<0


def test_fifteen_minute_completion():
    d=sample().drop(columns=['buy_signal','sell_signal','reason'])
    result=SlingShotStrategy(SlingShotConfig(bar_minutes=15)).generate_signals(d,as_of='2026-09-08T14:00:00Z')
    assert len(result)==2
    with pytest.raises(ValueError): SlingShotStrategy().generate_signals(d)
