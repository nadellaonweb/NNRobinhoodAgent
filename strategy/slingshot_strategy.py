"""SOXL v1.90 SlingShot port. Independent of the live MOST execution path.

Input: ordered, timezone-aware OHLCV bars (opening timestamps).
Supply htf_2h_bucket/htf_6h_bucket to reproduce TradingView session alignment;
otherwise buckets use midnight in market_timezone. History is replayed on each
call; retain sufficient history for HTF warmup and trade-state reconstruction.
"""
from dataclasses import dataclass
import numpy as np
import pandas as pd


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rma(s, n):
    """Wilder average with an SMA seed, skipping missing observations."""
    out = []; seed = []; value = np.nan
    for x in s:
        if not pd.isna(x):
            if pd.isna(value):
                seed.append(x)
                if len(seed) == n:
                    value = float(np.mean(seed))
            else:
                value = (value * (n - 1) + x) / n
        out.append(value)
    return pd.Series(out, index=s.index)


def rsi(s, n):
    d = s.diff(); up = rma(d.clip(lower=0), n); down = rma(-d.clip(upper=0), n)
    result = 100 - 100 / (1 + up / down)
    return result.mask(down == 0, 100).mask((up == 0) & (down != 0), 0)


def stoch(s, high, low, n):
    bottom = low.rolling(n).min(); width = high.rolling(n).max() - bottom
    return 100 * (s - bottom) / width.replace(0, np.nan)


def ursi(s, n, smooth, htf=False):
    upper = s.rolling(n, min_periods=1).max(); lower = s.rolling(n, min_periods=1).min()
    d = s.diff().mask(upper > upper.shift(), upper - lower).mask(
        (upper <= upper.shift()) & (lower < lower.shift()), lower - upper)
    num = rma(d, n); den = rma(d.abs(), n)
    u = (num / den * 50 + 50).mask(den == 0, 50)
    if not htf:
        return u, ema(u, smooth)
    # The supplied custom HTF engine seeds its EMA with an SMA.
    sig = pd.Series(np.nan, index=s.index); valid = u.dropna()
    if len(valid) >= smooth:
        start = valid.index[smooth - 1]; value = valid.iloc[:smooth].mean(); sig.loc[start] = value
        for i in valid.index[smooth:]:
            value += 2 / (smooth + 1) * (u.loc[i] - value); sig.loc[i] = value
    return u, sig


def normalize(close, buy, sell):
    state = 0; maximum = minimum = np.nan; values = []
    for c, b, s in zip(close, buy, sell):
        previous = state; state = 1 if b else -1 if s else state
        maximum = c if state > previous or pd.isna(maximum) else max(c, maximum)
        minimum = c if state < previous or pd.isna(minimum) else min(c, minimum)
        values.append((c - minimum) / (maximum - minimum) if maximum != minimum else .5)
    return pd.Series(values, index=close.index).rolling(3).mean() * 100


def mapped(s, knots):
    return pd.Series(np.interp(s, [x[0] for x in knots], [x[1] for x in knots]), index=s.index)


@dataclass(frozen=True)
class SlingShotConfig:
    bar_minutes: int = 30
    rsi_length: int = 14
    rsi_signal_length: int = 14
    stoch_smooth_k: int = 3
    stoch_rsi_length: int = 14
    stoch_length: int = 14
    ursi_length: int = 14
    ursi_signal_length: int = 14
    strong_sentiment: float = 70
    strong_ursi: float = 80
    capital_loss_pct: float = 3.5
    recovery_pct: float = 20
    late_green_max_gap_expansion_pct: float = .01
    late_green_min_extension_pct: float = .8
    market_timezone: str = 'America/New_York'

    def __post_init__(self):
        if self.bar_minutes not in (15, 30):
            raise ValueError('bar_minutes must be 15 or 30')
        for name in ('rsi_length', 'rsi_signal_length', 'stoch_smooth_k', 'stoch_rsi_length',
                     'stoch_length', 'ursi_length', 'ursi_signal_length'):
            if getattr(self, name) < 1:
                raise ValueError(f'{name} must be positive')
        if self.ursi_length < 2 or not 0 <= self.recovery_pct <= 100 or self.capital_loss_pct <= 0:
            raise ValueError('Invalid URSI length, recovery percentage, or capital loss percentage')


class SlingShotStrategy:
    def __init__(self, config=None):
        self.config = config or SlingShotConfig()

    def _sentiment(self, df):
        c, h, l, v = (df[k] for k in ('close', 'high', 'low', 'volume'))
        osc_knots = [(0, 0), (20, 25), (50, 50), (80, 75), (100, 100)]
        rr = rsi(c, 14)
        parts = [mapped(rr, [(0, 0), (30, 25), (50, 50), (70, 75), (100, 100)]),
                 mapped(stoch(c, h, l, 14).rolling(3).mean(), osc_knots),
                 mapped(stoch(rr, rr, rr, 14).rolling(3).mean(), osc_knots)]
        typical = (h + l + c) / 3; basis = typical.rolling(20).mean()
        dev = typical.rolling(20).apply(lambda x: np.mean(np.abs(x - x.mean())), raw=True)
        cci = ((typical - basis) / (.015 * dev)).mask(dev == 0, 0)
        parts.append(mapped(cci, [(-300, 0), (-100, 25), (0, 50), (100, 75), (300, 100)]))
        bbp = h + l - 2 * ema(c, 13); mid = bbp.rolling(100).mean(); spread = 2 * bbp.rolling(100).std(ddof=0)
        upper, lower = mid + spread, mid - spread
        def interp(x, hi, lo, rh, rl):
            return ((x - lo) * (rh - rl) / (hi - lo) + rl).mask(hi == lo, 50)
        power = pd.Series(np.select([bbp > upper, bbp > 0, bbp < lower],
            [np.where(bbp > 1.5 * upper, 100, interp(bbp, 1.5 * upper, upper, 100, 75)),
             interp(bbp, upper, upper * 0, 75, 50),
             np.where(bbp < 1.5 * lower, 0, interp(bbp, lower, 1.5 * lower, 25, 0))],
            default=interp(bbp, lower * 0, lower, 50, 25)), index=c.index)
        parts.append(power)
        mid = c.rolling(20).mean(); sd = 2 * c.rolling(20).std(ddof=0)
        parts += [normalize(c, c > mid, c < mid), normalize(c, c > mid + sd, c < mid - sd)]
        tr = pd.concat([h-l, (h-c.shift()).abs(), (l-c.shift()).abs()], axis=1).max(axis=1)
        atr = rma(tr, 10); bu = (h+l)/2 + 3*atr; bl = (h+l)/2 - 3*atr
        su = sl = prev_st = np.nan; trend = []
        for i in range(len(c)):
            if pd.isna(atr.iloc[i]): trend.append(np.nan); continue
            old_su, old_sl = su, sl
            su = bu.iloc[i] if pd.isna(su) or bu.iloc[i] < su or c.iloc[i-1] > su else su
            sl = bl.iloc[i] if pd.isna(sl) or bl.iloc[i] > sl or c.iloc[i-1] < sl else sl
            down = True if pd.isna(prev_st) else (c.iloc[i] <= su if prev_st == old_su else c.iloc[i] < sl)
            prev_st = su if down else sl; trend.append(prev_st)
        st = pd.Series(trend, index=c.index)
        parts.append(normalize(c, c > st, c < st))
        parts.append(c.rolling(25).corr(pd.Series(np.arange(len(c)), index=c.index)).fillna(0)*50+50)
        ph = pl = np.nan; ph_cross = pl_cross = False; bulls = []; bears = []
        for i in range(len(c)):
            if i >= 10:
                j = i-5
                if h.iloc[j] >= h.iloc[j-5:j].max() and h.iloc[j] > h.iloc[j+1:i+1].max(): ph = h.iloc[j]; ph_cross = False
                if l.iloc[j] <= l.iloc[j-5:j].min() and l.iloc[j] < l.iloc[j+1:i+1].min(): pl = l.iloc[j]; pl_cross = False
            bull = c.iloc[i] > ph and not ph_cross; bear = c.iloc[i] < pl and not pl_cross
            ph_cross |= bull; pl_cross |= bear; bulls.append(bull); bears.append(bear)
        parts.append(normalize(c, bulls, bears))
        local = df.time.dt.tz_convert(self.config.market_timezone)
        week = local.dt.tz_localize(None).dt.to_period('W-SUN')
        weight = v.groupby(week).cumsum().replace(0, np.nan)
        vw = (c*v).groupby(week).cumsum()/weight
        variance = ((c*c*v).groupby(week).cumsum()/weight - vw*vw).clip(lower=0)
        parts.append(normalize(c, c > vw+2*np.sqrt(variance), c < vw-2*np.sqrt(variance)).fillna(50))
        return pd.concat(parts, axis=1).mean(axis=1, skipna=False)

    def _htf(self, df, hours):
        p = self.config; local = df.time.dt.tz_convert(p.market_timezone)
        key = f'htf_{hours}h_bucket'
        buckets = df[key] if key in df else local.dt.floor(f'{hours}h', ambiguous=True, nonexistent='shift_forward')
        completed = []; rows = []; high = np.nan; previous_bucket = None
        for i, bucket in enumerate(buckets):
            if i and bucket != previous_bucket:
                completed.append(float(df.close.iloc[i-1])); completed = completed[-220:]; high = np.nan
            high = max(float(df.high.iloc[i]), high) if not pd.isna(high) else float(df.high.iloc[i])
            previous_bucket = bucket
            c = pd.Series(completed + [float(df.close.iloc[i])]); rr = rsi(c, p.rsi_length)
            rs = rr.rolling(p.rsi_signal_length).mean()
            # Preserve the supplied HTF engine's reuse of rsi_length.
            lo = rr.rolling(p.stoch_length).min(); width = rr.rolling(p.stoch_length).max()-lo
            raw = (100*(rr-lo)/width).mask(width == 0, 0)
            raw.iloc[:p.stoch_rsi_length+p.stoch_length-2] = np.nan
            k = raw.rolling(p.stoch_smooth_k).mean(); u, us = ursi(c, p.ursi_length, p.ursi_signal_length, True)
            basis = c.tail(20).mean(); sd = c.tail(20).std(ddof=0); w = 4*sd
            cp = (c.iloc[-1]-basis+2*sd)/w if len(c)>=20 and w else np.nan
            hp = (high-basis+2*sd)/w if len(c)>=20 and w else np.nan
            rows.append([rr.iloc[-1], rs.iloc[-1], k.iloc[-1], k.iloc[-2] if len(k)>1 else np.nan,
                         u.iloc[-1], us.iloc[-1], cp, hp])
        return pd.DataFrame(rows, columns=[f'{x}{hours}' for x in ('rsi','rsi_sig','k','k_prev','ursi','ursi_sig','close_pctb','high_pctb')])

    def calculate_indicators(self, df):
        d = df.copy().reset_index(drop=True)
        required = {'time','open','high','low','close','volume'}
        if not required.issubset(d): raise ValueError(f'Missing columns: {required-set(d)}')
        times = pd.to_datetime(d.time)
        if times.dt.tz is None: raise ValueError('time must be timezone-aware')
        d['time'] = times
        if not times.is_monotonic_increasing or times.duplicated().any(): raise ValueError('Bars must be ordered and unique')
        if len(d)>1 and ((times.diff().dropna() / pd.Timedelta(minutes=self.config.bar_minutes)) % 1 != 0).any():
            raise ValueError(f'Expected {self.config.bar_minutes}-minute bars; session gaps are allowed')
        if d[list(required-{'time'})].isna().any().any(): raise ValueError('OHLCV must not contain missing values')
        if d.empty: return d
        p = self.config; c = d.close
        d['sentiment'] = self._sentiment(d)
        d['rsi30'] = rsi(c,p.rsi_length); d['rsi_sig30'] = d.rsi30.rolling(p.rsi_signal_length).mean()
        d['ursi30'], d['ursi_sig30'] = ursi(c,p.ursi_length,p.ursi_signal_length)
        d['macd'] = ema(c,12)-ema(c,26); d['macd_sig'] = ema(d.macd,9)
        for n in (5,15,38,62): d[f'ema{n}'] = ema(c,n)
        d['upper_sling'] = d[['ema38','ema62']].max(axis=1)
        gap = d.ema38-d.ema62
        d['late_green_skip'] = (gap>0) & ((gap-gap.shift(3))/c*100>0) & ((gap-gap.shift(3))/c*100<=p.late_green_max_gap_expansion_pct) & ((c/d.upper_sling-1)*100>=p.late_green_min_extension_pct)
        d['sideways_pass'] = (c>=c.shift(3)*1.001) & (d.ema5>=d.ema15*1.0003)
        rr = rsi(c,14); k = stoch(rr,rr,rr,14).rolling(3).mean(); kd=k.rolling(3).mean()
        upper = c.rolling(20).mean()+2*c.rolling(20).std(ddof=0)
        d['extreme_bear'] = (c.shift()>upper.shift()) & (c<upper) & (k.shift()>90) & (kd.shift()>90)
        d['range_pos'] = ((c-d.low)/(d.high-d.low)).mask(d.high==d.low,.5)
        d = pd.concat([d,self._htf(d,2),self._htf(d,6)],axis=1)
        d['rsi_bull2'] = d.rsi2>d.rsi_sig2; d['ursi_bull2'] = d.ursi2>d.ursi_sig2
        d['pass2'] = d.rsi_bull2 | (d.k2>d.k_prev2)
        d['pass6'] = (d.rsi6>d.rsi_sig6) | ((d.ursi6>=40)&(d.ursi6>d.ursi6.shift())&d.rsi_bull2)
        d['prior_min2'] = d.close_pctb2.shift().rolling(48,min_periods=1).min()
        return d

    def generate_signals(self, df, *, as_of=None):
        """Replay confirmed candles. as_of filters unfinished bars by open+bar_minutes.

        Without as_of, the caller asserts all supplied bars are completed.
        buy_signal and sell_signal retain same-bar dual events from Pine; signal
        reports SELL in that case. Never route shadow early-exit diagnostics as orders.
        """
        d = df.copy()
        if as_of is not None:
            cutoff = pd.Timestamp(as_of)
            if cutoff.tzinfo is None: raise ValueError('as_of must be timezone-aware')
            d = d.loc[pd.to_datetime(d.time)+pd.Timedelta(minutes=self.config.bar_minutes)<=cutoff]
        return self._replay(self.calculate_indicators(d))

    def _replay(self, d):
        p=self.config; records=[]
        active=pending=rl=sl=stale=lock=full=seen_s=seen_u=strong=armed=False
        age=None; entry=target=np.nan
        for row in d.to_dict('records'):
            r=row; c=r['close']; buy=sell=skip=cancel=False; early=''; reason=''
            permission=r['pass2'] and r['pass6']; macd=r['macd']>r['macd_sig']
            if not permission: rl=sl=stale=lock=False; age=None
            elif not active and not stale and not lock:
                rl |= r['rsi30']>r['rsi_sig30']; sl |= r['sentiment']>55
                if rl and sl:
                    age=0 if age is None else age+1
                    if not macd and r['sentiment']>80 and age>=1: stale=True; rl=sl=False
                else: age=None
            if not active and permission and rl and sl and not stale and macd and r['sideways_pass'] and not lock:
                if r['late_green_skip']: skip=True; rl=sl=stale=False; age=None
                else:
                    active=True; pending=c<=r['upper_sling']; entry=c
                    target=c+(r['upper_sling']-c)*p.recovery_pct/100 if pending else np.nan
                    buy=not pending; armed=False; full=r['rsi_bull2'] and r['ursi_bull2']
                    seen_s=r['sentiment']>=p.strong_sentiment; seen_u=r['ursi30']>=p.strong_ursi; strong=seen_s and seen_u
                    rl=sl=False; age=None
            if active and pending and c>=target:
                pending=False; buy=True; entry=c; target=np.nan; armed=False
                full=r['rsi_bull2'] and r['ursi_bull2']; seen_s=r['sentiment']>=p.strong_sentiment; seen_u=r['ursi30']>=p.strong_ursi; strong=seen_s and seen_u
            if active:
                full |= r['rsi_bull2'] and r['ursi_bull2']
                seen_s |= r['sentiment']>=p.strong_sentiment; seen_u |= r['ursi30']>=p.strong_ursi; strong |= seen_s and seen_u
                extreme=r['extreme_bear']; pos=r['range_pos']; profit=(c/entry-1)*100
                if extreme and r['high_pctb2']>=.70 and r['close_pctb2']<1 and r['close_pctb6']>=.70 and pos<=.50: early='R1'
                elif extreme and r['prior_min2']<=.10 and .45<=r['high_pctb2']<=.55 and r['close_pctb6']<.60 and pos<=.35: early='R2'
                elif armed and c<r['ema5']: early='R3'
                if not armed and not early and extreme and profit>=10 and pos<=.55: armed=True
                momentum=r['ursi30']<r['ursi_sig30'] if full else r['rsi30']<r['rsi_sig30']
                state=r['sentiment']<(p.strong_sentiment if strong else 50) and momentum
                capital=profit<=-p.capital_loss_pct and r['macd']<r['macd_sig']
                if early or state or capital:
                    cancel=pending; sell=not pending; reason=early or ('CAPITAL' if capital else 'NORMAL')
                    if early: lock=True
                    active=pending=full=seen_s=seen_u=strong=armed=rl=sl=stale=False
                    entry=target=np.nan; age=None
            records.append(dict(signal='SELL' if sell else 'BUY' if buy else 'HOLD', reason=reason if sell or cancel else 'SLINGSHOT_ENTRY' if buy else '',
                setup='SLINGSHOT_V1_90', buy_signal=buy,sell_signal=sell,early_exit=early,
                pending_cancelled=cancel,late_green_skip_event=skip,in_trade=active,sling_pending=pending,
                entry_price=entry,sling_target=target,strong_mode=strong,full_2h_confirmed=full,r3_armed=armed,
                reentry_locked=lock,rsi_latch=rl,sentiment_latch=sl))
        if not records:
            return d.assign(signal=pd.Series(dtype=str),reason=pd.Series(dtype=str),setup=pd.Series(dtype=str))
        return pd.concat([d.reset_index(drop=True),pd.DataFrame(records)],axis=1)
