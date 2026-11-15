"""Alpaca market-data provider adapter (M0.7.10 adapter files, composed).

This is the only object other code may hold a reference to; nothing
outside `data_sources.providers.alpaca` may import `rest`, `models`,
`websocket`, etc. directly (spec/milestones/M01.md M1.3 Repository rule).
"""

from __future__ import annotations

from datetime import UTC, datetime

from trading_platform.data_sources.contracts import AdjustmentMode, OHLCVBar, Quote
from trading_platform.data_sources.providers.alpaca.health import ProviderHealth
from trading_platform.data_sources.providers.alpaca.mapper import map_bar, map_quote
from trading_platform.data_sources.providers.alpaca.rate_limit import (
    ALPACA_SAFE_REQUESTS_PER_MINUTE,
    TokenBucketRateLimiter,
)
from trading_platform.data_sources.providers.alpaca.rest import AlpacaRestClient
from trading_platform.data_sources.providers.alpaca.websocket import (
    EventDeduplicator,
    SubscriptionState,
)

FEED = "iex"


class AlpacaMarketDataProvider:
    """Canonical-contract-returning facade over the Alpaca Basic/IEX adapter."""

    def __init__(
        self,
        api_key_id: str,
        api_secret_key: str,
        *,
        rest_client: AlpacaRestClient | None = None,
    ) -> None:
        self._rest = rest_client or AlpacaRestClient(
            api_key_id,
            api_secret_key,
            feed=FEED,
            rate_limiter=TokenBucketRateLimiter(ALPACA_SAFE_REQUESTS_PER_MINUTE),
        )
        self.subscriptions = SubscriptionState()
        self.deduplicator = EventDeduplicator()

    def get_bars(
        self,
        instrument_id: str,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
        *,
        adjustment: AdjustmentMode = AdjustmentMode.RAW,
    ) -> list[OHLCVBar]:
        raw_bars = self._rest.get_bars_single(symbol, timeframe, start, end, adjustment="raw")
        received_at = datetime.now(UTC)
        return [
            map_bar(
                instrument_id=instrument_id,
                timeframe=timeframe,
                raw=raw,
                adjustment=adjustment,
                feed=FEED,
                received_at=received_at,
            )
            for raw in raw_bars
        ]

    def get_latest_quote(self, instrument_id: str, symbol: str) -> Quote:
        raw = self._rest.get_latest_quote(symbol)
        return map_quote(
            instrument_id=instrument_id,
            raw=raw,
            received_at=datetime.now(UTC),
        )

    def get_latest_bar(
        self,
        instrument_id: str,
        symbol: str,
        timeframe: str = "1Min",
        *,
        adjustment: AdjustmentMode = AdjustmentMode.RAW,
    ) -> OHLCVBar:
        raw = self._rest.get_latest_bar(symbol)
        return map_bar(
            instrument_id=instrument_id,
            timeframe=timeframe,
            raw=raw,
            adjustment=adjustment,
            feed=FEED,
            received_at=datetime.now(UTC),
        )

    def health(self, *, probe_symbol: str = "AAPL") -> ProviderHealth:
        return self._rest.health(probe_symbol=probe_symbol)

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> AlpacaMarketDataProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
