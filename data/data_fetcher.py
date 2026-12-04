from datetime import datetime, timedelta, timezone

import pandas as pd

from core.config import Config
from core.logger import setup_logger
from execution.mcp_client import StreamableHttpMcpClient

logger = setup_logger()
BAR_COLUMNS = ["time", "open", "high", "low", "close", "volume"]


class DataFetcher:
    def __init__(self):
        self.client = StreamableHttpMcpClient(
            Config.ROBINHOOD_MCP_URL,
            token=Config.ROBINHOOD_MCP_TOKEN,
        )

    def fetch_bars(
        self,
        symbol: str,
        days: int = 10,
        start: str | datetime | None = None,
        end: str | datetime | None = None,
        timeframe: str = "5Min",
        bounds: str | None = None,
    ) -> pd.DataFrame:
        bounds = bounds or Config.robinhood_data_bounds()
        if end is None:
            end_dt = datetime.now(timezone.utc)
        else:
            end_dt = pd.to_datetime(end).to_pydatetime()
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)

        if start is None:
            start_dt = end_dt - timedelta(days=days)
            logger.info(f"Fetching {symbol} data for last {days} days")
        else:
            start_dt = pd.to_datetime(start).to_pydatetime()
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=timezone.utc)
            logger.info(f"Fetching {symbol} data from {start_dt.date()} to {end_dt.date()}")

        if self._should_chunk_request(start_dt, end_dt, timeframe, bounds):
            return self._fetch_robinhood_bars_chunked(
                symbol,
                start_dt,
                end_dt,
                timeframe,
                bounds,
            )

        return self._fetch_robinhood_bars(symbol, start_dt, end_dt, timeframe, bounds)

    @staticmethod
    def _should_chunk_request(
        start_dt: datetime,
        end_dt: datetime,
        timeframe: str,
        bounds: str,
    ) -> bool:
        if timeframe == "1Day":
            return False
        return end_dt - start_dt > DataFetcher._robinhood_chunk_size(bounds)

    @staticmethod
    def _robinhood_chunk_size(bounds: str | None = None) -> timedelta:
        if (bounds or Config.robinhood_data_bounds()) == "24_5":
            return timedelta(days=14)
        return timedelta(days=60)

    def _fetch_robinhood_bars_chunked(
        self,
        symbol: str,
        start_dt: datetime,
        end_dt: datetime,
        timeframe: str,
        bounds: str,
    ) -> pd.DataFrame:
        chunk_size = self._robinhood_chunk_size(bounds)
        logger.info(
            f"Fetching {symbol} {timeframe} data in {chunk_size.days}-day chunks"
        )

        frames = []
        chunk_start = start_dt
        while chunk_start < end_dt:
            chunk_end = min(chunk_start + chunk_size, end_dt)
            chunk_df = self._fetch_robinhood_bars(
                symbol,
                chunk_start,
                chunk_end,
                timeframe,
                bounds,
            )
            if not chunk_df.empty:
                frames.append(chunk_df)
            chunk_start = chunk_end

        if not frames:
            return pd.DataFrame(columns=BAR_COLUMNS)

        df = pd.concat(frames, ignore_index=True)
        return (
            df.drop_duplicates(subset=["time"])
            .sort_values("time")
            .reset_index(drop=True)
        )

    def _fetch_robinhood_bars(
        self,
        symbol: str,
        start_dt: datetime,
        end_dt: datetime,
        timeframe: str,
        bounds: str | None = None,
    ) -> pd.DataFrame:
        bounds = bounds or Config.robinhood_data_bounds()
        interval, resample_rule = self._robinhood_interval_for_timeframe(timeframe)
        result = self.client.call_tool(
            "get_equity_historicals",
            {
                "symbols": [symbol.upper()],
                "start_time": self._format_utc(start_dt),
                "end_time": self._format_utc(end_dt),
                "interval": interval,
                "bounds": bounds,
                "adjustment_type": "split",
            },
        )
        rows = self._extract_robinhood_bars(result)
        if not rows:
            logger.warning("No data returned from Robinhood MCP")
            return pd.DataFrame(columns=BAR_COLUMNS)

        df = pd.DataFrame(rows)
        df["time"] = pd.to_datetime(df["time"], utc=True)
        for column in ("open", "high", "low", "close", "volume"):
            df[column] = pd.to_numeric(df[column], errors="coerce")
        df = df.dropna(subset=["time", "open", "high", "low", "close"])
        df = df.sort_values("time")
        df = df[BAR_COLUMNS]

        if resample_rule:
            df = self._resample_bars(df, resample_rule)

        logger.info(f"Fetched {len(df)} candles")
        return df.reset_index(drop=True)

    @staticmethod
    def _format_utc(value: datetime) -> str:
        return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
            "+00:00",
            "Z",
        )

    @staticmethod
    def _robinhood_interval_for_timeframe(timeframe: str) -> tuple[str, str | None]:
        intervals = {
            "1Day": ("day", None),
            "3Min": ("minute", "3min"),
            "5Min": ("5minute", None),
            "10Min": ("10minute", None),
            "15Min": ("5minute", "15min"),
        }
        if timeframe not in intervals:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        return intervals[timeframe]

    @classmethod
    def _extract_robinhood_bars(cls, data):
        bars = []
        if isinstance(data, list):
            for item in data:
                bars.extend(cls._extract_robinhood_bars(item))
            return bars
        if not isinstance(data, dict):
            return bars

        if cls._looks_like_bar(data):
            bars.append(cls._normalize_robinhood_bar(data))
            return bars

        for key in ("historicals", "bars", "results", "items", "data"):
            value = data.get(key)
            if value is not None:
                bars.extend(cls._extract_robinhood_bars(value))
        if bars:
            return bars
        for value in data.values():
            if isinstance(value, (dict, list)):
                bars.extend(cls._extract_robinhood_bars(value))
        return bars

    @staticmethod
    def _looks_like_bar(item: dict) -> bool:
        return any(key in item for key in ("open", "begins_at", "start_time", "time")) and (
            "close" in item or "close_price" in item
        )

    @staticmethod
    def _normalize_robinhood_bar(item: dict) -> dict:
        return {
            "time": (
                item.get("time")
                or item.get("timestamp")
                or item.get("begins_at")
                or item.get("start_time")
            ),
            "open": item.get("open") or item.get("open_price"),
            "high": item.get("high") or item.get("high_price"),
            "low": item.get("low") or item.get("low_price"),
            "close": item.get("close") or item.get("close_price"),
            "volume": item.get("volume") or 0,
        }

    @staticmethod
    def _resample_bars(df: pd.DataFrame, rule: str) -> pd.DataFrame:
        resampled = (
            df.set_index("time")
            .resample(rule, label="left", closed="left")
            .agg({
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            })
            .dropna(subset=["open", "high", "low", "close"])
            .reset_index()
        )
        return resampled
