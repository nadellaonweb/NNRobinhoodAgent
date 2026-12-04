# SlingShot v1.90

`slingshot_strategy.py` implements the supplied SOXL indicator independently of
MOST. It does not modify the live runner, submit orders, or send alerts.
The original source is preserved in `references/slingshot_v1_90.pine`.

```python
from strategy.slingshot_strategy import SlingShotStrategy, SlingShotConfig

strategy = SlingShotStrategy(SlingShotConfig(recovery_pct=20))
result = strategy.generate_signals(bars, as_of="2026-12-03T21:00:00Z")
```

Supply ascending, unique 30-minute OHLCV bars with timezone-aware opening
`time` timestamps. `as_of` excludes unfinished candles. Without it all supplied
bars are assumed closed. Missing sessions are allowed; do not substitute hourly
bars (spacing validation cannot distinguish missing bars from a coarser feed).

Higher-timeframe buckets default to midnight-anchored 2h/6h intervals in
America/New_York. For TradingView alignment, supply `htf_2h_bucket` and
`htf_6h_bucket` columns containing the actual bucket identifier for each bar.
Match the chart's regular/extended-hours selection. Weekly VWAP resets on the
local calendar week. It begins accumulating at the first supplied bar; supply
history beginning before the week of interest.

Use ample warmup: the higher-timeframe Stoch RSI needs roughly 30 six-hour
candles with default settings, and recursive calculations depend on earlier
history. The HTF arrays retain 220 completed closes, like the Pine source.
Trade state is replayed from the start of each input, not persisted externally.
For reproducible decisions, replay a consistent history beginning before the
setup/trade of interest; do not use a sliding four-day live window.

Outputs include `signal`, `reason`, `buy_signal`, `sell_signal`,
`sling_pending`, `sling_target`, `pending_cancelled`, `early_exit`,
`strong_mode`, `full_2h_confirmed`, and indicator diagnostics.

The Pine ordering is preserved: entry and exit can both occur on one candle.
Both event columns remain true; the single `signal` column gives SELL priority.
`early_exit` can describe a cancelled shadow trade with no real position:
only `sell_signal` represents the Pine general SELL event. No broker should
route raw early-exit diagnostics directly as sell orders.

The 3.5% capital exit also requires bearish MACD at candle close. It is not a
broker stop or a guaranteed maximum loss. “Prior 24h” remains a 48-bar lookback,
matching the source. The source's HTF Stoch RSI reuses its RSI-length input;
that behavior is retained. Late-green skipping clears latches, but conditions
can populate them again on a later bar, matching the source.

Validation covers state transitions, candle completion, and prefix causality.
Numerical parity with a TradingView export has not been established. Session
alignment, initial history, flat-series behavior, pivot ties, and indicator
seeding require comparison against exported chart values before live use.

## 15-minute backtest

Set `SlingShotConfig(bar_minutes=15)` for 15-minute candles. This changes bar
validation and completed-candle filtering, not indicator lengths or bar-count
rules. The 3-bar progress check becomes 45 minutes; the 48-bar historical check
becomes 12 trading hours. Higher-timeframe periods remain 2h/6h.

`run_slingshot_backtest.py` reads cached OHLCV and produces signals, round trips,
equity curves, and a JSON summary. It uses next-bar-open fills, full-cash integer
share sizing, flat initial state, and 0/5 bps per-side slippage scenarios. Its
regular-session HTF buckets are anchored at 09:30 ET, unlike the strategy's
midnight default. Indicator warmup precedes the scored window.

```bash
python3 run_slingshot_backtest.py \
  --input results/slingshot_soxl_15m_150d_input.csv \
  --start 2026-09-05T00:00:00-07:00 \
  --end 2026-12-04T00:00:00-07:00
```

## SOXL paper agent

`run_slingshot_paper.py` is a separate, paper-only runner. It does not import a
broker. It can send explicitly labelled simulated-fill alerts to Discord. Its data client permits only SOXL historical-data requests in the selected session. There is no live-order switch, and existing MOST
processes, account positions, launch agents, and `.env` settings are untouched.

Run one paper update (initializes flat on the first run):

```bash
python3 run_slingshot_paper.py
```

Run continuously in the foreground (Ctrl-C stops it):

```bash
python3 run_slingshot_paper.py --loop
```

Defaults are $10,000 initial simulated cash, full-cash whole-share sizing,
15-minute candles, 20% recovery, 5 basis points slippage per side, and no
commissions. `SLINGSHOT_MARKET_HOURS=all_day_hours` selects Robinhood `24_5`
data. This includes overnight, premarket, regular, and after-hours bars from
Sunday 20:00 ET through Friday 20:00 ET, subject to available broker data.
Higher-timeframe 2h/6h buckets anchor at 20:00 ET for each trading day.
`--market-hours regular_hours` restores regular-only filtering and a 09:30 ET
anchor. Original indicator bar counts remain unchanged. The previous 90-day
backtest used regular-session candles; its results do not validate all-day performance. Only
completed candles made from three completed 5-minute source bars are accepted.
The first fetch supplies 60 calendar days for indicator warmup. If indicators
are not ready, the update fails without recording a paper trade.

The first run chooses the next 15-minute opening boundary as the paper start
and ignores all historical entry setups. Later polls replay from that fixed
start with the original warmup history. They simulate next-bar-open fills;
a fill is reported only after that next bar has completed, so this is a candle
replay paper simulator, not a tick-level fill emulator. Queued Friday signals
can fill at the next available session's open, as in the backtest.

Results are under `results/slingshot_paper_all_day_hours/` by default
(`results/slingshot_paper_regular_hours/` for regular-only runs):

- `paper.sqlite3`: authoritative frozen bars, settings, summary, and ledgers.
- `summary.json`: balance, open paper position, pending signals, and strategy state.
- `trades.csv`: completed simulated round trips.
- `signals.csv` and `equity.csv`: signal and account history.

SQLite commits new data and ledgers together; failed updates roll back.
Repeated polls and restarts replay deterministically without duplicate trades.
An exclusive lock rejects a second runner using the same directory. A settings
or strategy-implementation change requires a new state directory. Frozen bars
are never revised in place; data corrections or subsequent corporate-action
adjustments require a fresh paper run. Regular-mode intraday missing candles halt the update until the feed supplies
them. All-day mode accepts gaps in sparse overnight data and records their count
as `data_gap_count`; it does not manufacture candles or fill prices. Incomplete
15-minute source groups are still excluded. Holidays and closures depend on the
provider's returned data; full-session omissions are not independently validated. Keep the machine awake while polling; after downtime the
runner catches up simulated candles, not real orders.

Offline replay must use an explicit separate directory:

```bash
python3 run_slingshot_paper.py --market-hours regular_hours \
  --input results/slingshot_soxl_15m_150d_input.csv \
  --as-of 2026-09-05T00:00:00-07:00 \
  --state-dir results/slingshot_paper_validation
python3 run_slingshot_paper.py --market-hours regular_hours \
  --input results/slingshot_soxl_15m_150d_input.csv \
  --as-of 2026-12-04T00:00:00-07:00 \
  --state-dir results/slingshot_paper_validation
```

No background service is installed automatically. Offline validation output is
separate from the operational default directory.


### Paper Discord alerts

`SLINGSHOT_DISCORD_WEBHOOK_URL` configures the authorized channel
`1537252054840381492` in server `1498146817794113687`. The sender verifies both
identifiers before posting. The dedicated setting currently uses the existing
Ripster webhook for that channel; MOST and Ripster settings remain unchanged.

Online paper runs automatically send simulated BUY and SELL fill notifications
when this setting is present. Every message says PAPER and that no real order
was placed. SELL alerts include realized paper profit/loss and the exit reason.
Signals waiting for a next-bar fill are not sent as executed trades. There are
no webhook sends during `--input` offline replay.

`discord.sqlite3` stores the activation timestamp and delivery queue separately
from the paper ledger. It ignores older historical fills, suppresses delivered
events on repeated polls/restarts, and retries failures on subsequent polls.
If delivery succeeds at Discord but the response is lost or the process exits
before recording success, a retry can produce a duplicate; Discord webhooks do
not provide an exactly-once guarantee. Notifications cannot change paper fills.
A successful connection test has been posted; this does not start the runner.

An all-day paper polling process was started on request. Its output is appended
to `logs/slingshot_paper_all_day.log`. No login/autostart service is installed.
Session settings are stored in the ledger and cannot be changed in place.
