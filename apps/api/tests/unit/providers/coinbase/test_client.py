import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.coinbase.client import CoinbaseMarketDataProvider
from trading_platform.data_sources.providers.coinbase.models import Granularity
from trading_platform.data_sources.providers.coinbase.rest import CoinbaseRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "coinbase"


def test_get_candles_returns_canonical_bars() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v3/brokerage/market/products/BTC-USD/candles"
        assert request.url.params["granularity"] == "ONE_MINUTE"
        payload = json.loads((FIXTURES / "btc_usd_candles.json").read_text(encoding="utf-8"))
        return httpx.Response(200, json=payload)

    rest_client = CoinbaseRestClient(transport=httpx.MockTransport(handler))
    with CoinbaseMarketDataProvider(rest_client=rest_client) as provider:
        bars = provider.get_bars(
            "CRYPTO:COINBASE:BTC-USD",
            "BTC-USD",
            start=datetime(2026, 9, 10, tzinfo=UTC),
            end=datetime(2026, 9, 10, 1, tzinfo=UTC),
            granularity=Granularity.ONE_MINUTE,
        )

    assert len(bars) == 2
    assert all(b.source == "coinbase" for b in bars)


def test_health_reports_up_when_probe_succeeds() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads((FIXTURES / "btc_usd_candles.json").read_text(encoding="utf-8"))
        return httpx.Response(200, json=payload)

    rest_client = CoinbaseRestClient(transport=httpx.MockTransport(handler))
    with CoinbaseMarketDataProvider(rest_client=rest_client) as provider:
        assert provider.health().status == "UP"
