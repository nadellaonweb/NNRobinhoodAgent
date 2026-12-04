import pandas as pd

from core.config import Config
from strategy.most_strategy import MostStrategy
from strategy.most_only_strategy import MostOnlyStrategy


class FixedTrailMostStrategy(MostStrategy):
    def moving_average(self, df, src):
        return df["trail1_input"]


class FixedTrailMostOnlyStrategy(MostOnlyStrategy):
    def moving_average(self, df, src):
        return df["trail1_input"]


def test_soxl_uses_pasted_most_default_percent():
    assert Config.most_percent_for_symbol("SOXL") == 2.5


def crossover_df():
    return pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=3, freq="5min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-05-15 10:00",
                periods=3,
                freq="5min",
                tz="America/New_York",
            ),
            "open": [100.0, 95.0, 99.0],
            "high": [101.0, 96.0, 100.0],
            "low": [99.0, 94.0, 98.0],
            "close": [100.0, 95.0, 110.0],
            "volume": [1000, 1000, 1000],
            "trail1_input": [100.0, 95.0, 99.0],
        }
    )


def test_most_strategy_buy_uses_trail_cross_above():
    df = crossover_df()

    result = FixedTrailMostStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "BUY"
    assert result.loc[2, "setup"] == "MOST_CROSSOVER"


def test_most_strategy_bullish_state_does_not_repeat_buy():
    df = crossover_df()
    df["trail1_input"] = [100.0, 101.0, 102.0]

    result = FixedTrailMostStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "HOLD"


def test_most_strategy_buy_requires_close_above_entry_ema():
    df = crossover_df()
    df["close"] = [100.0, 95.0, 95.0]

    result = FixedTrailMostStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "HOLD"


def test_most_strategy_buy_blocks_lower_low_structure_same_day():
    df = pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=8, freq="5min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-05-15 10:00",
                periods=8,
                freq="5min",
                tz="America/New_York",
            ),
            "open": [100.0] * 8,
            "high": [111.0] * 8,
            "low": [104.0, 102.0, 90.0, 101.0, 103.0, 85.0, 100.0, 99.0],
            "close": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 95.0, 110.0],
            "volume": [1000] * 8,
            "trail1_input": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 95.0, 110.0],
        }
    )

    result = FixedTrailMostStrategy().generate_signals(df)

    assert result.loc[7, "signal"] == "HOLD"
    assert result.loc[7, "hold_reason"] == "lower_low_structure"


def test_most_strategy_lower_low_filter_uses_same_day_only():
    df = pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=8, freq="5min", tz="UTC"),
            "time_et": pd.to_datetime(
                [
                    "2026-05-14 15:35",
                    "2026-05-14 15:40",
                    "2026-05-14 15:45",
                    "2026-05-14 15:50",
                    "2026-05-14 15:55",
                    "2026-05-15 10:00",
                    "2026-05-15 10:05",
                    "2026-05-15 10:10",
                ]
            ).tz_localize("America/New_York"),
            "open": [100.0] * 8,
            "high": [111.0] * 8,
            "low": [104.0, 102.0, 90.0, 101.0, 103.0, 85.0, 100.0, 99.0],
            "close": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 95.0, 110.0],
            "volume": [1000] * 8,
            "trail1_input": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 95.0, 110.0],
        }
    )

    result = FixedTrailMostStrategy().generate_signals(df)

    assert result.loc[7, "signal"] == "BUY"
    assert result.loc[7, "hold_reason"] == ""


def test_most_strategy_sell_uses_trail_cross_below():
    df = crossover_df()
    df["trail1_input"] = [100.0, 101.0, 96.0]

    result = FixedTrailMostStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "SELL"
    assert result.loc[2, "setup"] == "MOST_CROSSUNDER"
    assert result.loc[2, "reason"] == "MOST Trail1 crossed below Trail2"


def test_most_only_strategy_uses_only_trail_crosses():
    df = pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=4, freq="5min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-05-15 10:00",
                periods=4,
                freq="5min",
                tz="America/New_York",
            ),
            "open": [100.0, 95.0, 99.0, 96.0],
            "high": [101.0, 96.0, 100.0, 97.0],
            "low": [99.0, 94.0, 98.0, 95.0],
            "close": [100.0, 95.0, 110.0, 96.0],
            "volume": [1000, 1000, 1000, 1000],
            "trail1_input": [100.0, 95.0, 99.0, 96.0],
        }
    )

    result = FixedTrailMostOnlyStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "BUY"
    assert result.loc[2, "setup"] == "MOST_ONLY_CROSSOVER"
    assert result.loc[3, "signal"] == "SELL"
    assert result.loc[3, "setup"] == "MOST_ONLY_CROSSUNDER"


def test_most_only_strategy_buy_requires_close_above_entry_ema():
    df = crossover_df()
    df["close"] = [100.0, 95.0, 95.0]

    result = FixedTrailMostOnlyStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "HOLD"


def test_most_only_strategy_can_disable_entry_ema_filter(monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_ENTRY_EMA_FILTER_ENABLED", False)
    df = crossover_df()
    df["close"] = [100.0, 95.0, 95.0]

    result = FixedTrailMostOnlyStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "BUY"


def test_most_only_strategy_carryover_buy_after_close_crosses_entry_ema(monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_CARRYOVER_BUY_ENABLED", True)
    df = pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=5, freq="5min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-05-15 10:00",
                periods=5,
                freq="5min",
                tz="America/New_York",
            ),
            "open": [100.0, 95.0, 98.0, 104.0, 105.0],
            "high": [101.0, 96.0, 99.0, 106.0, 107.0],
            "low": [99.0, 94.0, 97.0, 103.0, 104.0],
            "close": [100.0, 95.0, 98.0, 105.0, 106.0],
            "ema_entry": [100.0, 96.0, 100.0, 101.0, 102.0],
            "volume": [1000] * 5,
            "trail1_input": [100.0, 95.0, 99.0, 100.0, 101.0],
        }
    )

    result = FixedTrailMostOnlyStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "HOLD"
    assert result.loc[3, "signal"] == "BUY"
    assert result.loc[3, "setup"] == "MOST_ONLY_CARRYOVER"
    assert result.loc[3, "reason"] == (
        "MOST carryover BUY: close crossed above entry EMA while Trail1 above Trail2"
    )
    assert result.loc[4, "signal"] == "HOLD"


def test_most_only_strategy_carryover_buy_respects_lower_low_filter(monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_CARRYOVER_BUY_ENABLED", True)
    df = pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=4, freq="5min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-05-15 10:00",
                periods=4,
                freq="5min",
                tz="America/New_York",
            ),
            "open": [100.0, 95.0, 98.0, 104.0],
            "high": [101.0, 96.0, 99.0, 106.0],
            "low": [99.0, 94.0, 97.0, 103.0],
            "close": [100.0, 95.0, 98.0, 105.0],
            "ema_entry": [100.0, 96.0, 100.0, 101.0],
            "volume": [1000] * 4,
            "trail1_input": [100.0, 95.0, 99.0, 100.0],
        }
    )
    strategy = FixedTrailMostOnlyStrategy()
    monkeypatch.setattr(
        strategy,
        "lower_low_structure_exists",
        lambda _df, current_pos: current_pos == 3,
    )

    result = strategy.generate_signals(df)

    assert result.loc[2, "signal"] == "HOLD"
    assert result.loc[3, "signal"] == "HOLD"


def test_most_only_strategy_can_disable_carryover_buy(monkeypatch):
    monkeypatch.setattr("core.config.Config.MOST_CARRYOVER_BUY_ENABLED", False)
    df = pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=4, freq="5min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-05-15 10:00",
                periods=4,
                freq="5min",
                tz="America/New_York",
            ),
            "open": [100.0, 95.0, 98.0, 104.0],
            "high": [101.0, 96.0, 99.0, 106.0],
            "low": [99.0, 94.0, 97.0, 103.0],
            "close": [100.0, 95.0, 98.0, 105.0],
            "ema_entry": [100.0, 96.0, 100.0, 101.0],
            "volume": [1000] * 4,
            "trail1_input": [100.0, 95.0, 99.0, 100.0],
        }
    )

    result = FixedTrailMostOnlyStrategy().generate_signals(df)

    assert result.loc[2, "signal"] == "HOLD"
    assert result.loc[3, "signal"] == "HOLD"


def test_most_only_strategy_buy_blocks_lower_low_structure():
    df = pd.DataFrame(
        {
            "time": pd.date_range("2026-05-15 14:00", periods=8, freq="5min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-05-15 10:00",
                periods=8,
                freq="5min",
                tz="America/New_York",
            ),
            "open": [100.0] * 8,
            "high": [111.0] * 8,
            "low": [104.0, 102.0, 90.0, 101.0, 103.0, 85.0, 100.0, 99.0],
            "close": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 95.0, 110.0],
            "volume": [1000] * 8,
            "trail1_input": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 95.0, 110.0],
        }
    )

    result = FixedTrailMostOnlyStrategy().generate_signals(df)

    assert result.loc[7, "signal"] == "HOLD"
    assert result.loc[7, "hold_reason"] == "lower_low_structure"
