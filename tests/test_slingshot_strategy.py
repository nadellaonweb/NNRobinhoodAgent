import unittest
import numpy as np
import pandas as pd
from strategy.slingshot_strategy import SlingShotStrategy, SlingShotConfig, rma


def row(**kw):
    r=dict(close=100.,pass2=True,pass6=True,macd=1.,macd_sig=0.,rsi30=60.,rsi_sig30=50.,
        sentiment=60.,sideways_pass=True,late_green_skip=False,upper_sling=99.,rsi_bull2=False,
        ursi_bull2=False,ursi30=60.,ursi_sig30=50.,extreme_bear=False,range_pos=.5,
        high_pctb2=.6,close_pctb2=.6,close_pctb6=.6,prior_min2=.3,ema5=99.)
    r.update(kw); return r


class TestSlingShot(unittest.TestCase):
    def setUp(self): self.strategy=SlingShotStrategy()

    def run_rows(self,*rows): return self.strategy._replay(pd.DataFrame(rows))

    def test_fixed_twenty_percent_recovery(self):
        d=self.run_rows(row(upper_sling=110),row(close=101,upper_sling=120),row(close=102))
        self.assertEqual(d.signal.tolist(),['HOLD','HOLD','BUY'])
        self.assertEqual(d.sling_target.iloc[0],102)
        self.assertEqual(d.sling_target.iloc[1],102)
        self.assertEqual(d.entry_price.iloc[2],102)

    def test_shadow_cancel_does_not_sell(self):
        d=self.run_rows(row(upper_sling=110),row(close=99,sentiment=40,rsi30=40))
        self.assertTrue(d.pending_cancelled.iloc[-1]); self.assertFalse(d.sell_signal.any())

    def test_shadow_early_diagnostic_and_lock(self):
        d=self.run_rows(row(upper_sling=110),row(extreme_bear=True,high_pctb2=.8,close_pctb6=.8))
        self.assertEqual(d.early_exit.iloc[-1],'R1'); self.assertFalse(d.sell_signal.any())
        self.assertTrue(d.reentry_locked.iloc[-1])

    def test_capital_requires_bearish_macd(self):
        d=self.run_rows(row(),row(close=96),row(close=96,macd=-1))
        self.assertEqual(d.signal.tolist(),['BUY','HOLD','SELL'])
        self.assertEqual(d.reason.iloc[-1],'CAPITAL')

    def test_latched_confirmation_and_permission_reset(self):
        d=self.run_rows(row(sentiment=40),row(rsi30=40))
        self.assertEqual(d.signal.tolist(),['HOLD','BUY'])
        d=self.run_rows(row(sentiment=40),row(pass6=False),row(rsi30=40))
        self.assertFalse(d.buy_signal.any())

    def test_ursi_graduation_persists(self):
        d=self.run_rows(row(rsi_bull2=True,ursi_bull2=True),row(sentiment=40,rsi30=40),
                        row(sentiment=40,ursi30=40))
        self.assertEqual(d.signal.tolist(),['BUY','HOLD','SELL'])

    def test_strong_thresholds_need_not_coincide(self):
        d=self.run_rows(row(sentiment=75),row(ursi30=85),row(sentiment=65,rsi30=40))
        self.assertEqual(d.signal.iloc[-1],'SELL')

    def test_r3_only_fires_later(self):
        d=self.run_rows(row(),row(close=111,extreme_bear=True,ema5=112),row(close=110,ema5=111))
        self.assertEqual(d.signal.tolist(),['BUY','HOLD','SELL'])
        self.assertEqual(d.early_exit.iloc[-1],'R3')

    def test_same_bar_events_preserved(self):
        d=self.run_rows(row(extreme_bear=True,high_pctb2=.8,close_pctb6=.8))
        self.assertTrue(d.buy_signal.iloc[0]); self.assertTrue(d.sell_signal.iloc[0])

    def test_r2_exit_and_lock_reset(self):
        d=self.run_rows(row(),row(extreme_bear=True,high_pctb2=.5,close_pctb6=.5,
            prior_min2=.05,range_pos=.3),row(),row(pass6=False),row())
        self.assertEqual(d.early_exit.iloc[1],'R2')
        self.assertEqual(d.signal.tolist(),['BUY','SELL','HOLD','HOLD','BUY'])

    def test_late_green_skip_and_stale_macd(self):
        d=self.run_rows(row(late_green_skip=True))
        self.assertTrue(d.late_green_skip_event.iloc[0])
        self.assertFalse(d.in_trade.iloc[0])
        d=self.run_rows(row(macd=-1,sentiment=85),row(macd=-1,sentiment=85),row())
        self.assertFalse(d.buy_signal.any())

    def test_rma_seed(self):
        self.assertEqual(rma(pd.Series([1.,2.,3.,6.]),3).iloc[2:].tolist(),[2.,10/3])

    def test_indicator_causality_and_validation(self):
        rng=np.random.default_rng(5); c=100+np.cumsum(rng.normal(0,.4,180))
        d=pd.DataFrame(dict(time=pd.date_range('2026-01-01',periods=len(c),freq='30min',tz='UTC'),
            open=c,high=c+1,low=c-1,close=c,volume=100.))
        full=self.strategy.generate_signals(d)
        prefix=self.strategy.generate_signals(d.iloc[:150])
        pd.testing.assert_frame_equal(full.iloc[:150].reset_index(drop=True),prefix)
        closed=self.strategy.generate_signals(d,as_of=d.time.iloc[150])
        self.assertEqual(len(closed),150)
        with self.assertRaises(ValueError): self.strategy.generate_signals(d.assign(time=d.time.dt.tz_localize(None)))
        with self.assertRaises(ValueError): SlingShotConfig(recovery_pct=101)


if __name__=='__main__': unittest.main()
