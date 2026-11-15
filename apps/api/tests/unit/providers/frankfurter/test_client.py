import json
from datetime import date
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.frankfurter.client import FrankfurterFxProvider
from trading_platform.data_sources.providers.frankfurter.rest import FrankfurterRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "frankfurter"


def test_get_all_rates_returns_canonical_observations() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads((FIXTURES / "rates_base_usd.json").read_text(encoding="utf-8"))
        return httpx.Response(200, json=payload)

    rest_client = FrankfurterRestClient(transport=httpx.MockTransport(handler))
    with FrankfurterFxProvider(rest_client=rest_client) as provider:
        observations = provider.get_all_rates(base="USD", retrieved_at=date(2026, 9, 13))

    assert len(observations) == 3
    assert all(o.source == "frankfurter" for o in observations)
