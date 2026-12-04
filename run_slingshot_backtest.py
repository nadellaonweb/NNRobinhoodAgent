"""Offline SlingShot replay using cached OHLCV; never connects to a broker."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from strategy.slingshot_strategy import SlingShotStrategy, SlingShotConfig


def simulate(signals, initial_cash=10000., slippage_bps=0.):
    cash=initial_cash; qty=0; entry=0.; entry_time=None; trades=[]; curve=[]; queued=[]
    for r in signals.to_dict('records'):
        for side, reason in queued:
            if side=='BUY' and qty==0:
                price=r['open']*(1+slippage_bps/10000); qty=int(cash/price)
                if qty:
                    cash-=qty*price; entry=price; entry_time=r['time']
            elif side=='SELL' and qty:
                price=r['open']*(1-slippage_bps/10000); pnl=qty*(price-entry)
                cash+=qty*price
                trades.append(dict(entry_time=str(entry_time),exit_time=str(r['time']),shares=qty,
                    entry_price=entry,exit_price=price,pnl=pnl,return_pct=(price/entry-1)*100,reason=reason))
                qty=0
        queued=[]
        if r['buy_signal']: queued.append(('BUY','SLINGSHOT_ENTRY'))
        if r['sell_signal']: queued.append(('SELL',r['reason']))
        curve.append(dict(time=r['time'],equity=cash+qty*r['close'],cash=cash,shares=qty))
    equity=pd.Series([initial_cash]+[r['equity'] for r in curve]); pnl=[t['pnl'] for t in trades]
    positive=sum(max(x,0) for x in pnl); negative=-sum(min(x,0) for x in pnl)
    last=signals.iloc[-1]; bh_qty=int(initial_cash/(signals.iloc[0]['open']*(1+slippage_bps/10000)))
    bh_equity=initial_cash-bh_qty*signals.iloc[0]['open']*(1+slippage_bps/10000)+bh_qty*last['close']
    summary=dict(initial_cash=initial_cash,final_equity=float(equity.iloc[-1]),return_pct=float((equity.iloc[-1]/initial_cash-1)*100),
        max_drawdown_pct=float((equity/equity.cummax()-1).min()*100),closed_trades=len(trades),
        wins=sum(x>0 for x in pnl),losses=sum(x<0 for x in pnl),win_rate_pct=100*sum(x>0 for x in pnl)/len(pnl) if pnl else None,
        realized_pnl=sum(pnl),profit_factor=positive/negative if negative else None,
        buy_hold_return_pct=(bh_equity/initial_cash-1)*100,slippage_bps_per_side=slippage_bps,
        open_position=dict(shares=qty,entry_price=entry,entry_time=str(entry_time),unrealized_pnl=qty*(last['close']-entry)) if qty else None,
        unfilled_final_bar_signals=queued)
    return summary,pd.DataFrame(trades),pd.DataFrame(curve)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',required=True); parser.add_argument('--start',required=True); parser.add_argument('--end',required=True)
    parser.add_argument('--bar-minutes',type=int,default=15); parser.add_argument('--output',default='results/slingshot_soxl_15m_90d')
    args=parser.parse_args(); start=pd.Timestamp(args.start); end=pd.Timestamp(args.end)
    df=pd.read_csv(args.input); df['time']=pd.to_datetime(df.time,utc=True)
    df=df.loc[df.time+pd.Timedelta(minutes=args.bar_minutes)<=end].reset_index(drop=True)
    strategy=SlingShotStrategy(SlingShotConfig(bar_minutes=args.bar_minutes))
    # Anchor HTF bars to 09:30 ET on each regular session, including shortened days.
    local=df.time.dt.tz_convert('America/New_York'); anchor=local.dt.normalize()+pd.Timedelta(hours=9,minutes=30)
    for hours in (2,6):
        df[f'htf_{hours}h_bucket']=anchor+((local-anchor)//pd.Timedelta(hours=hours))*pd.Timedelta(hours=hours)
    print(f'Calculating indicators on {len(df)} bars, with pre-window warmup',flush=True)
    indicators=strategy.calculate_indicators(df)
    window=indicators.loc[(indicators.time>=start)&(indicators.time<end)].reset_index(drop=True)
    if window.empty: raise RuntimeError('No bars in requested window')
    warmup_ready=bool(window[['rsi_sig2','rsi_sig6','k2','k6','ursi_sig2','ursi_sig6','sentiment']].iloc[0].notna().all())
    if not warmup_ready: raise RuntimeError('Insufficient warmup at start of requested window')
    signals=strategy._replay(window)
    base=Path(args.output); base.parent.mkdir(parents=True,exist_ok=True)
    signals.to_csv(str(base)+'_signals.csv',index=False)
    summary=dict(symbol='SOXL',bar_minutes=args.bar_minutes,start=str(start),end_exclusive=str(end),
        first_bar=str(window.time.iloc[0]),last_bar=str(window.time.iloc[-1]),bars=len(window),session='regular',
        warmup_bars=int((df.time<start).sum()),warmup_ready=warmup_ready,
        assumptions=['Start flat; pre-window data warms indicators only','Full available cash, integer shares, no leverage',
            'Orders fill at next available bar open; overnight/session gaps retained','No commissions; 0 and 5 bps per-side slippage scenarios',
            'Literal Pine bar counts retained: 3 bars = 45 minutes; 48 bars = 12 trading hours',
            '2h/6h buckets anchored at 09:30 America/New_York','Mark open positions at final close; no forced liquidation',
            'Python port not numerically verified against TradingView export'])
    for cost in (0.,5.):
        result,trades,curve=simulate(signals,slippage_bps=cost); label=f'{int(cost)}bps'
        summary[label]=result; trades.to_csv(str(base)+f'_{label}_trades.csv',index=False); curve.to_csv(str(base)+f'_{label}_equity.csv',index=False)
    Path(str(base)+'_summary.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary,indent=2))


if __name__=='__main__': main()
