import pandas as pd

from backtest.regime_utils import get_daily_regime_map


class EmptyFetcher:
    def fetch_bars(self, symbol, days):
        return pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])


def test_daily_regime_map_empty_data_returns_empty_map():
    assert get_daily_regime_map(EmptyFetcher(), days=60) == {}
