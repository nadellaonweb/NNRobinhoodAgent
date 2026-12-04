import pandas as pd
import pytest

from strategy.ripster_ema_cloud_strategy import RipsterEmaCloudStrategy


def sample_df(closes):
    return pd.DataFrame(
        {
            "time": pd.date_range("2026-07-05", periods=len(closes), freq="10min", tz="UTC"),
            "time_et": pd.date_range(
                "2026-07-04 20:00",
                periods=len(closes),
                freq="10min",
                tz="America/New_York",
            ),
            "open": closes,
            "high": [value + 1 for value in closes],
            "low": [value - 1 for value in closes],
            "close": closes,
            "volume": [1000] * len(closes),
        }
    )


def test_ripster_ema_cloud_buy_on_selected_cloud_cross_above():
    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 1",
        source="close",
        lengths={"EMA Cloud 1": (1, 2)},
    )

    result = strategy.generate_signals(sample_df([10.0, 8.0, 12.0]))

    assert result.loc[2, "signal"] == "BUY"
    assert result.loc[2, "setup"] == "RIPSTER_EMA_CLOUD_CROSSOVER"
    assert result.loc[2, "reason"] == "EMA Cloud 1 short MA crossed above long MA"


def test_ripster_ema_cloud_sell_on_selected_cloud_cross_below():
    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 1",
        source="close",
        lengths={"EMA Cloud 1": (1, 2)},
    )

    result = strategy.generate_signals(sample_df([10.0, 12.0, 8.0]))

    assert result.loc[2, "signal"] == "SELL"
    assert result.loc[2, "setup"] == "RIPSTER_EMA_CLOUD_CROSSUNDER"
    assert result.loc[2, "reason"] == "EMA Cloud 1 short MA crossed below long MA"


def test_ripster_ema_cloud_uses_selected_cloud_lengths():
    strategy = RipsterEmaCloudStrategy(
        ma_type="SMA",
        signal_cloud="EMA Cloud 2",
        source="close",
        lengths={
            "EMA Cloud 1": (1, 2),
            "EMA Cloud 2": (2, 3),
        },
    )

    result = strategy.generate_signals(sample_df([10.0, 9.0, 8.0, 14.0]))

    assert result.loc[3, "signal"] == "BUY"
    assert result.loc[3, "signal_short_ma"] == result.loc[3, "ema_cloud_2_short_ma"]
    assert result.loc[3, "signal_long_ma"] == result.loc[3, "ema_cloud_2_long_ma"]


def test_ripster_ema_cloud_rejects_unsupported_ma_type():
    with pytest.raises(ValueError, match="Unsupported MA type"):
        RipsterEmaCloudStrategy(ma_type="WMA")


def test_ripster_ema_cloud_rejects_non_selectable_signal_cloud():
    with pytest.raises(ValueError, match="Unsupported signal cloud"):
        RipsterEmaCloudStrategy(signal_cloud="EMA Cloud 4")
