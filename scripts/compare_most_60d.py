"""Read-only broker history download and MOST strategy comparison. Never places orders."""
import argparse
import json
import sys
from collections import defaultdict, deque
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.config import Config
from data.data_fetcher import DataFetcher
from data.market_hours import filter_regular_trading_hours
from indicators.technical_indicators import add_indicators
from execution.mcp_client import StreamableHttpMcpClient
from strategy.most_only_strategy import MostOnlyStrategy

OUT = ROOT / 'results/most_60d_comparison_20261001'
SYMBOLS = Config.most_symbols()

def save(name, value):
    (OUT/name).write_text(json.dumps(value, indent=2, default=str)+'\n')

def download():
    OUT.mkdir(exist_ok=True)
    meta_path = OUT/'period.json'
    if not meta_path.exists():
        end = pd.Timestamp.now(tz='UTC').floor('10min')
        save('period.json', {'start':str(end-pd.Timedelta(days=60)), 'end_exclusive':str(end)})
    meta = json.loads(meta_path.read_text())
    start,end = pd.Timestamp(meta['start']),pd.Timestamp(meta['end_exclusive'])
    fetcher = DataFetcher()
    for symbol in SYMBOLS:
        path=OUT/f'{symbol}_bars.json'
        if path.exists(): continue
        df=fetcher.fetch_bars(symbol,start=start-pd.Timedelta(days=14),end=end,timeframe='10Min')
        assert not df.empty, symbol
        df.to_json(path,orient='records',date_format='iso')
        print(symbol,len(df),'bars saved',flush=True)
    if not (OUT/'orders.json').exists():
        client=StreamableHttpMcpClient(Config.ROBINHOOD_MCP_URL)
        assert Config.ROBINHOOD_ACCOUNT_NUMBER, 'No configured agent account'
        args={'account_number':Config.ROBINHOOD_ACCOUNT_NUMBER}
        orders=[]; cursors=set()
        while True:
            response=client.call_tool('get_equity_orders',args)
            data=response.get('data',response)
            orders.extend(data.get('orders') or [])
            print('Order history rows',len(orders),flush=True)
            cursor=data.get('next')
            if not cursor: break
            assert cursor not in cursors, 'Repeated pagination cursor'
            cursors.add(cursor); args['cursor']=cursor
        # Account numbers are deliberately not saved.
        save('orders.json',orders)

def summary(trades):
    pnls=[float(t['pnl']) for t in trades]
    wins=[p for p in pnls if p>1e-9]; losses=[p for p in pnls if p < -1e-9]
    return {'closed_trades':len(pnls),'wins':len(wins),'losses':len(losses),'breakeven':len(pnls)-len(wins)-len(losses),'win_rate_pct':100*len(wins)/len(pnls) if pnls else 0,'realized_pnl':sum(pnls),'gross_profit':sum(wins),'gross_loss':sum(losses),'profit_factor':sum(wins)/-sum(losses) if losses else None}

def simulate(df,symbol):
    position=None; trades=[]; entries=0
    qty=Config.order_size_for_symbol(symbol)
    assert qty>0
    for row in df.to_dict('records'):
        # Completed-bar signal, idealized execution at that close.
        time=pd.Timestamp(row['time'])+pd.Timedelta(minutes=10)
        if position is not None and (row['signal']=='SELL' or row['most_trail1']<row['most_trail2']):
            trades.append({'symbol':symbol,'entry_time':position['time'],'exit_time':str(time),'quantity':qty,'entry_price':position['price'],'exit_price':row['close'],'pnl':qty*(row['close']-position['price'])})
            position=None
        elif position is None and row['signal']=='BUY':
            position={'time':str(time),'price':row['close']}; entries+=1
    unrealized=qty*(df.iloc[-1]['close']-position['price']) if position else 0.0
    return trades,dict(summary(trades),entries=entries,unrealized_pnl=unrealized,open_position=position)

def analyze():
    meta=json.loads((OUT/'period.json').read_text()); start=pd.Timestamp(meta['start']); end=pd.Timestamp(meta['end_exclusive'])
    output={'period':meta,'assumptions':{'symbols':SYMBOLS,'timeframe':'10Min','percent':Config.MOST_PERCENT,'source':Config.MOST_SOURCE,'moving_average':Config.MOST_MA_TYPE,'period':Config.MOST_PERIOD,'session':Config.ROBINHOOD_MARKET_HOURS,'carryover':False,'execution':'Completed signal-bar close, zero slippage/fees, start flat, no forced ending liquidation, configured fixed share quantity; continuous 14-day warmup, not rolling four-day live polling replay','old_logic':'EMA50 and lower-low filters enabled','current_logic':'Both filters disabled'},'coverage':{},'simulations':{}}
    variants={'current':False,'old_control':True}
    for name,enabled in variants.items():
        Config.MOST_ENTRY_EMA_FILTER_ENABLED=enabled;Config.MOST_LOWER_LOW_FILTER_ENABLED=enabled;Config.MOST_CARRYOVER_BUY_ENABLED=False
        all_trades=[];by_symbol={}
        for symbol in SYMBOLS:
            df=pd.read_json(OUT/f'{symbol}_bars.json');df['time']=pd.to_datetime(df['time'],utc=True)
            df=df.sort_values('time').drop_duplicates('time').reset_index(drop=True)
            df=df[df.time+pd.Timedelta(minutes=10)<=end]
            df=add_indicators(filter_regular_trading_hours(df))
            Config.MOST_PERCENT=Config.most_percent_for_symbol(symbol)
            df=MostOnlyStrategy().generate_signals(df)
            warmup=int((df.time<start).sum()); assert warmup>=50
            df=df[(df.time>=start)&(df.time<end)].reset_index(drop=True);assert len(df)>0
            output['coverage'][symbol]={'bars':len(df),'warmup_bars':warmup,'first':str(df.time.iloc[0]),'last':str(df.time.iloc[-1])}
            trades,stats=simulate(df,symbol);all_trades.extend(trades);by_symbol[symbol]=stats
        output['simulations'][name]={'summary':dict(summary(all_trades),unrealized_pnl=sum(x['unrealized_pnl'] for x in by_symbol.values())),'symbols':by_symbol,'trades':all_trades}
    orders=json.loads((OUT/'orders.json').read_text())
    fills=[]
    for o in orders:
        if o['symbol'] not in SYMBOLS:continue
        for e in o.get('executions') or []:
            fills.append(dict(e,symbol=o['symbol'],side=o['side'],placed_agent=o.get('placed_agent'),order_id=o['id']))
    fills.sort(key=lambda f:f['timestamp'])
    assert len({f['id'] for f in fills})==len(fills)
    queues=defaultdict(deque);closed=[];unmatched=[];inwindow=[]
    for f in fills:
        ts=pd.Timestamp(f['timestamp']);qty=float(f['quantity']);price=float(f['price']);fee=float(f.get('fees') or 0)
        if ts>=end:continue
        if start<=ts:inwindow.append(f)
        if f['side']=='buy':
            queues[f['symbol']].append({'quantity':qty,'price':price,'time':f['timestamp'],'source':f['placed_agent'],'fee_per_share':fee/qty})
        else:
            pnl=0;matched=0;entry_sources=set();entry_times=[]
            while qty>1e-9 and queues[f['symbol']]:
                lot=queues[f['symbol']][0];take=min(qty,lot['quantity']);pnl+=take*(price-lot['price']-lot['fee_per_share']);matched+=take;qty-=take;lot['quantity']-=take
                entry_sources.add(lot['source']);entry_times.append(lot['time'])
                if lot['quantity']<1e-9:queues[f['symbol']].popleft()
            if start<=ts:
                if qty>1e-9:unmatched.append({'symbol':f['symbol'],'time':str(ts),'quantity':qty})
                if matched:
                    closed.append({'symbol':f['symbol'],'exit_time':str(ts),'entry_times':entry_times,'quantity':matched,'exit_price':price,'pnl':pnl-fee*matched/float(f['quantity']),'sell_source':f['placed_agent'],'buy_sources':sorted(entry_sources),'fully_matched':qty<1e-9,'order_id':f['order_id']})
    agent_closed=[t for t in closed if t['sell_source']=='agentic' and t['buy_sources']==['agentic'] and t['fully_matched']]
    # Aggregate multiple fills of the same sell order to avoid counting one order twice.
    grouped={}
    for t in agent_closed:
        if t['order_id'] not in grouped:grouped[t['order_id']]=dict(t)
        else:
            grouped[t['order_id']]['pnl']+=t['pnl'];grouped[t['order_id']]['quantity']+=t['quantity']
    agent_closed=list(grouped.values())
    output['actual']={'summary':summary(agent_closed),'symbols':{s:summary([t for t in agent_closed if t['symbol']==s]) for s in SYMBOLS},'trades':agent_closed,'source':'Robinhood execution history, FIFO matched buys/sells, fees deducted; both sides placed_agent=agentic; not independently strategy-tagged','all_account_orders_fetched':len(orders),'in_window_fills':len(inwindow),'in_window_sources':dict(pd.Series([f['placed_agent'] for f in inwindow]).value_counts().items()),'unmatched_sells':unmatched,'excluded_closed_fills':len(closed)-len([t for t in closed if t['sell_source']=='agentic' and t['buy_sources']==['agentic'] and t['fully_matched']]),'in_window_quantities':sorted(set(float(f['quantity']) for f in inwindow)),'open_lots':{s:list(q) for s,q in queues.items() if q}}
    save('comparison.json',output)
    for name,value in output['simulations'].items():print(name,json.dumps(value['summary']),flush=True)
    print('actual',json.dumps(output['actual']['summary']),flush=True)
    print('actual audit',json.dumps({k:v for k,v in output['actual'].items() if k not in ['summary','symbols','trades','open_lots']}),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--download',action='store_true');a=p.parse_args()
    if a.download:download()
    else:analyze()
