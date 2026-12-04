import pandas as pd

from agent.most_only_agent import MostOnlyAgent
import live_loop_most_only
import run_most_only_live


def test_should_send_weekly_report_only_on_friday():
    assert live_loop_most_only.should_send_weekly_report(
        pd.Timestamp("2026-05-15 16:05", tz="America/New_York")
    )
    assert not live_loop_most_only.should_send_weekly_report(
        pd.Timestamp("2026-05-14 16:05", tz="America/New_York")
    )


def test_startup_status_detail_includes_order_mode_and_symbols(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.Config.ROBINHOOD_ORDER_MODE", "DISABLED")
    monkeypatch.setattr(MostOnlyAgent, "state_path", str(tmp_path / "missing.json"))
    monkeypatch.setattr(
        "core.config.Config.MOST_SYMBOLS",
        ["SOXL", "TSLL", "TECL", "NVDL"],
    )

    assert (
        live_loop_most_only.startup_status_detail()
        == "Robinhood MOST-only Agent | "
        "OrderMode=DISABLED | "
        "Symbols=['SOXL', 'TSLL', 'TECL', 'NVDL'] | "
        "Timeframes={'SOXL': '5Min', 'TSLL': '5Min', 'TECL': '5Min', "
        "'NVDL': '5Min'} | "
        "OpenPositions=[]"
    )


def test_startup_status_detail_includes_open_positions(tmp_path, monkeypatch):
    state_path = tmp_path / "most_only_paper_state.json"
    state_path.write_text(
        """
{
  "positions": {
    "TSLL": {
      "entry_price": 12.14,
      "initial_qty": 1
    }
  }
}
""".strip()
    )
    monkeypatch.setattr(MostOnlyAgent, "state_path", str(state_path))

    assert "OpenPositions=['TSLL qty=1 entry=12.14']" in (
        live_loop_most_only.startup_status_detail()
    )


def test_log_most_only_diagnostics_includes_hold_context(monkeypatch):
    messages = []
    monkeypatch.setattr(
        run_most_only_live.logger,
        "info",
        lambda message: messages.append(message),
    )

    run_most_only_live.log_most_only_diagnostics(
        "SOXL",
        pd.Series(
            {
                "most_trail1": 211.63,
                "most_trail2": 205.28,
                "signal": "HOLD",
                "close": 216.30,
                "ema_entry": 220.00,
                "hold_reason": "lower_low_structure",
            }
        ),
    )

    assert messages == [
        "SOXL: MOST-only state | trail1=211.63 above trail2=205.28 | "
        "signal=HOLD | close=216.30 | ema_entry=220.00 | "
        "close_vs_ema=below | hold_reason=lower_low_structure"
    ]


def test_completed_bars_waits_for_exact_close_and_normalizes_timezone():
    df = pd.DataFrame({
        'time': pd.to_datetime(['2026-10-01T14:00:00Z', '2026-10-01T14:10:00Z']),
        'close': [100.0, 110.0],
    })
    before = run_most_only_live.completed_bars(
        df, '10Min', pd.Timestamp('2026-10-01 10:09:59.999', tz='America/New_York')
    )
    assert before.empty
    at_close = run_most_only_live.completed_bars(
        df, '10Min', pd.Timestamp('2026-10-01T14:10:00Z')
    )
    assert at_close['close'].tolist() == [100.0]
    assert len(df) == 2


def test_bar_checkpoint_survives_reopening_and_rejects_older_data(tmp_path):
    path = tmp_path / 'bars.sqlite3'
    claim = run_most_only_live.claim_completed_bar
    assert claim('SOXL', '10Min', '2026-10-01T14:00:00Z', path)
    assert not claim('SOXL', '10Min', '2026-10-01T10:00:00-04:00', path)
    assert not claim('SOXL', '10Min', '2026-10-01T13:50:00Z', path)
    assert claim('SOXL', '10Min', '2026-10-01T14:10:00Z', path)
    assert claim('TSLL', '10Min', '2026-10-01T14:00:00Z', path)
    assert claim('SOXL', '5Min', '2026-10-01T14:00:00Z', path)


def test_live_runner_ignores_intrabar_buy_and_processes_closed_candle_once(tmp_path, monkeypatch):
    from core.config import Config
    # The third bar creates a bullish crossover intrabar, then reverses before close.
    df = pd.DataFrame({
        'time': pd.date_range('2026-10-01T14:00:00Z', periods=3, freq='10min'),
        'open': [100.0, 90.0, 90.0], 'high': [100.0, 90.0, 120.0],
        'low': [100.0, 90.0, 90.0], 'close': [100.0, 90.0, 120.0],
        'volume': [100, 100, 100],
    })
    processed = []

    class FakeFetcher:
        def fetch_bars(self, *args, **kwargs):
            return df.copy()

    class FakeAgent:
        def process_symbol(self, symbol, row, regime):
            processed.append((symbol, row['time'], row['signal']))

    monkeypatch.setattr(Config, 'validate_security', lambda: None)
    monkeypatch.setattr(Config, 'MOST_SYMBOLS', ['SOXL'])
    monkeypatch.setattr(Config, 'SYMBOL_SETTINGS', {'SOXL': {'TIMEFRAME': '10Min'}})
    monkeypatch.setattr(Config, 'MOST_SOURCE', 'close')
    monkeypatch.setattr(Config, 'MOST_MA_TYPE', 'EMA')
    monkeypatch.setattr(Config, 'MOST_PERIOD', 3)
    monkeypatch.setattr(Config, 'MOST_PERCENT', 2.5)
    monkeypatch.setattr(Config, 'MOST_ENTRY_EMA_FILTER_ENABLED', False)
    monkeypatch.setattr(Config, 'MOST_LOWER_LOW_FILTER_ENABLED', False)
    monkeypatch.setattr(Config, 'MOST_CARRYOVER_BUY_ENABLED', False)
    monkeypatch.setattr(Config, 'ROBINHOOD_MARKET_HOURS', 'all_day_hours')
    monkeypatch.setattr(run_most_only_live, 'DataFetcher', FakeFetcher)
    monkeypatch.setattr(run_most_only_live, 'MostOnlyAgent', FakeAgent)
    monkeypatch.setattr(run_most_only_live, 'get_daily_regime_map', lambda *a, **k: {})
    monkeypatch.setattr(run_most_only_live, 'minimum_indicator_bars', lambda: 2)
    monkeypatch.setattr(run_most_only_live, 'add_indicators', lambda d: d)
    monkeypatch.setattr(run_most_only_live, 'BAR_CHECKPOINT_PATH', tmp_path / 'bars.sqlite3')

    raw = run_most_only_live.MostOnlyStrategy().generate_signals(df)
    assert raw.iloc[-1]['signal'] == 'BUY'
    run_most_only_live.main(as_of=pd.Timestamp('2026-10-01T14:25:00Z'))
    assert processed == [('SOXL', pd.Timestamp('2026-10-01T14:10:00Z'), 'SELL')]
    # A new main()/agent instance on every poll still reads the durable checkpoint.
    run_most_only_live.main(as_of=pd.Timestamp('2026-10-01T14:29:00Z'))
    assert len(processed) == 1
    df.loc[2, 'close'] = 90.0
    run_most_only_live.main(as_of=pd.Timestamp('2026-10-01T14:30:00Z'))
    assert processed[-1] == ('SOXL', pd.Timestamp('2026-10-01T14:20:00Z'), 'HOLD')
    assert len(processed) == 2
    run_most_only_live.main(as_of=pd.Timestamp('2026-10-01T14:35:00Z'))
    assert len(processed) == 2


def test_bad_checkpoint_fails_closed(tmp_path):
    import sqlite3
    import pytest
    path = tmp_path / 'broken.sqlite3'
    path.write_text('not a database')
    with pytest.raises(sqlite3.DatabaseError):
        run_most_only_live.claim_completed_bar('SOXL', '10Min', '2026-10-01T14:00:00Z', path)
