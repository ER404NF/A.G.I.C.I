"""Coinbase Advanced Trade public REST client (M0.18.5).

Only `/market/products/{product_id}/candles` was individually
fetched-and-confirmed live (see `__init__.py`); it is the only endpoint
implemented here for now.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from trading_platform.data_sources.coinbase_gate import refuse_coinbase
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.providers.coinbase.models import (
    CoinbaseCandle,
    CoinbaseCandlesResponse,
    Granularity,
)

BASE_URL = "https://api.coinbase.com/api/v3/brokerage"


class CoinbaseRestClient:
    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        if http is None and transport is None:
            refuse_coinbase(base_url)
        self._client = (
            http
            if http is not None
            else ProviderHttp(provider="coinbase", base_url=base_url, transport=transport)
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> CoinbaseRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self, product_id: str = "BTC-USD") -> ProviderHealth:
        """M0.37: a two-minute window of one-minute candles, one request, no retry."""
        now = datetime.now(UTC)
        params = {
            "start": str(int((now - timedelta(minutes=2)).timestamp())),
            "end": str(int(now.timestamp())),
            "granularity": Granularity.ONE_MINUTE.value,
        }
        return self._client.probe(f"/market/products/{product_id}/candles", params=params)

    def get_candles(
        self,
        product_id: str,
        *,
        start: datetime,
        end: datetime,
        granularity: Granularity,
    ) -> list[CoinbaseCandle]:
        params = {
            "start": str(int(start.timestamp())),
            "end": str(int(end.timestamp())),
            "granularity": granularity.value,
        }
        response = self._client.get(f"/market/products/{product_id}/candles", params=params)
        response.raise_for_status()
        return CoinbaseCandlesResponse.model_validate(response.json()).candles
