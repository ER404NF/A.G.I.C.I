import json
from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.providers.bls.rest import (
    MAX_SERIES_PER_REQUEST_REGISTERED,
    MAX_SERIES_PER_REQUEST_UNREGISTERED,
    BlsRestClient,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "bls"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_get_timeseries_posts_expected_body() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_load("cpi_timeseries.json"))

    client = BlsRestClient(transport=httpx.MockTransport(handler))
    response = client.get_timeseries(["CUUR0000SA0"], start_year=2025, end_year=2026)

    assert seen["body"] == {"seriesid": ["CUUR0000SA0"], "startyear": "2025", "endyear": "2026"}
    assert response.status == "REQUEST_SUCCEEDED"
    assert len(response.Results.series[0].data) == 2


def test_get_timeseries_includes_registration_key_when_provided() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_load("cpi_timeseries.json"))

    client = BlsRestClient(registration_key="secret-key", transport=httpx.MockTransport(handler))
    client.get_timeseries(["CUUR0000SA0"], start_year=2025, end_year=2026)

    assert seen["body"]["registrationkey"] == "secret-key"


def test_rejects_too_many_series_for_unregistered_access() -> None:
    client = BlsRestClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=_load("cpi_timeseries.json"))
        )
    )
    too_many = [f"SERIES{i}" for i in range(MAX_SERIES_PER_REQUEST_UNREGISTERED + 1)]
    with pytest.raises(ValueError, match="unregistered"):
        client.get_timeseries(too_many, start_year=2025, end_year=2026)


def test_registered_access_allows_up_to_50_series() -> None:
    handler = lambda r: httpx.Response(200, json=_load("cpi_timeseries.json"))  # noqa: E731
    client = BlsRestClient(registration_key="secret-key", transport=httpx.MockTransport(handler))
    exactly_max = [f"SERIES{i}" for i in range(MAX_SERIES_PER_REQUEST_REGISTERED)]
    client.get_timeseries(exactly_max, start_year=2025, end_year=2026)  # must not raise
