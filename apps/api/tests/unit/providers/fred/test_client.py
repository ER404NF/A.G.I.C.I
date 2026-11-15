import json
from datetime import date
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.fred.client import FredMacroDataProvider

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "fred"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_get_point_in_time_observations_returns_canonical_observations() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_load("cpi_observations.json"))

    from trading_platform.data_sources.providers.fred.rest import FredRestClient

    rest_client = FredRestClient("fake-key", transport=httpx.MockTransport(handler))
    with FredMacroDataProvider("fake-key", rest_client=rest_client) as provider:
        observations = provider.get_point_in_time_observations(
            "CPIAUCSL", unit="Index", as_of=date(2026, 9, 10)
        )

    assert len(observations) == 3
    assert observations[0].series_id == "CPIAUCSL"
    assert observations[2].value is None
