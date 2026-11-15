import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.providers.fred.rest import FredQueryMode, FredRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "fred"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_rejects_empty_api_key() -> None:
    with pytest.raises(ValueError, match="api_key"):
        FredRestClient("")


def test_revised_research_mode_sends_no_realtime_params() -> None:
    seen_params = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_params.update(request.url.params)
        return httpx.Response(200, json=_load("cpi_observations.json"))

    client = FredRestClient("fake-key", transport=httpx.MockTransport(handler))
    observations = client.get_series_observations("CPIAUCSL", mode=FredQueryMode.REVISED_RESEARCH)

    assert "realtime_start" not in seen_params
    assert "realtime_end" not in seen_params
    assert len(observations) == 3
    assert observations[2].value == "."  # missing-value marker preserved raw


def test_point_in_time_mode_requires_as_of() -> None:
    client = FredRestClient(
        "fake-key",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=_load("cpi_observations.json"))
        ),
    )
    with pytest.raises(ValueError, match="POINT_IN_TIME"):
        client.get_series_observations("CPIAUCSL", mode=FredQueryMode.POINT_IN_TIME)


def test_revised_research_mode_rejects_an_as_of_date() -> None:
    client = FredRestClient(
        "fake-key",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=_load("cpi_observations.json"))
        ),
    )
    with pytest.raises(ValueError, match="REVISED_RESEARCH"):
        client.get_series_observations(
            "CPIAUCSL", mode=FredQueryMode.REVISED_RESEARCH, as_of=date(2018, 1, 1)
        )


def test_point_in_time_mode_sends_matching_realtime_start_and_end() -> None:
    seen_params = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_params.update(request.url.params)
        return httpx.Response(200, json=_load("cpi_observations.json"))

    client = FredRestClient("fake-key", transport=httpx.MockTransport(handler))
    client.get_series_observations(
        "CPIAUCSL", mode=FredQueryMode.POINT_IN_TIME, as_of=date(2018, 6, 1)
    )
    assert seen_params["realtime_start"] == "2018-06-01"
    assert seen_params["realtime_end"] == "2018-06-01"
