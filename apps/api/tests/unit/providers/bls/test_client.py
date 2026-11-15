import json
from datetime import date
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.bls.client import BlsLaborDataProvider
from trading_platform.data_sources.providers.bls.rest import BlsRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "bls"


def test_get_observations_returns_canonical_observations() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads((FIXTURES / "cpi_timeseries.json").read_text(encoding="utf-8"))
        return httpx.Response(200, json=payload)

    rest_client = BlsRestClient(transport=httpx.MockTransport(handler))
    with BlsLaborDataProvider(rest_client=rest_client) as provider:
        observations = provider.get_observations(
            "CUUR0000SA0",
            start_year=2025,
            end_year=2026,
            unit="Index",
            ingested_at=date(2026, 9, 13),
        )

    assert len(observations) == 2
    assert observations[0].series_id == "CUUR0000SA0"
