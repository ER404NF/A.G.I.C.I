"""Coinbase provider facade, composing `rest.py` + `mapper.py` + `websocket.py`."""

from __future__ import annotations

from datetime import UTC, datetime

from trading_platform.data_sources.contracts import OHLCVBar
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.coinbase.mapper import map_candle
from trading_platform.data_sources.providers.coinbase.models import Granularity
from trading_platform.data_sources.providers.coinbase.rest import CoinbaseRestClient
from trading_platform.data_sources.providers.coinbase.websocket import SequenceGapDetector

__all__ = ["CoinbaseMarketDataProvider"]


class CoinbaseMarketDataProvider:
    def __init__(self, *, rest_client: CoinbaseRestClient | None = None) -> None:
        self._rest = rest_client or CoinbaseRestClient()
        self.sequence_gaps = SequenceGapDetector()

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> CoinbaseMarketDataProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get_bars(
        self,
        instrument_id: str,
        product_id: str,
        *,
        start: datetime,
        end: datetime,
        granularity: Granularity,
    ) -> list[OHLCVBar]:
        """Named `get_bars` (not `get_candles`) to match the shared
        `MarketDataProvider` protocol alongside `AlpacaMarketDataProvider`;
        the underlying REST endpoint/response still call these "candles"
        (Coinbase's own terminology), see `rest.py`."""
        raw_candles = self._rest.get_candles(
            product_id, start=start, end=end, granularity=granularity
        )
        received_at = datetime.now(UTC)
        return [
            map_candle(
                instrument_id=instrument_id,
                granularity=granularity,
                raw=raw,
                received_at=received_at,
            )
            for raw in raw_candles
        ]

    def health(self, *, probe_product_id: str = "BTC-USD") -> ProviderHealth:
        """M0.37: a minimal-cost probe — a single 1-minute BTC-USD candle."""
        return self._rest.health(probe_product_id)
