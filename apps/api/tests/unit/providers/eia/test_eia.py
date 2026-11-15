"""The EIA API v2 adapter (M0.13), against structures from EIA's technical documentation.

The fixtures follow the documentation's examples (the retail-sales route, the data envelope, the
error shape) with invented values. No request is made to EIA.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.data_sources.providers.eia.client import EiaEnergyDataProvider
from trading_platform.data_sources.providers.eia.mapper import map_rows, parse_value, period_start
from trading_platform.data_sources.providers.eia.models import parse_data, parse_metadata
from trading_platform.data_sources.providers.eia.rest import (
    EIA_RETRY_POLICY,
    EIA_SAFE_REQUESTS_PER_MINUTE,
    MAX_PAGES,
    MAX_ROWS_PER_REQUEST,
    EiaApiError,
    EiaRestClient,
)
from trading_platform.data_sources.raw_model import ProviderSchemaDrift

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "eia"
KEY = "EIA-KEY-DO-NOT-LEAK-0123456789"
TODAY = date(2026, 11, 3)


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make(handler):  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    slept: list[float] = []
    metrics = DataMetrics()

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = ProviderHttp(
        provider="eia",
        transport=httpx.MockTransport(recording),
        metrics=metrics,
        sleep=slept.append,
        jitter=lambda: 0.0,
        retry=EIA_RETRY_POLICY,
    )
    return EiaRestClient(KEY, http=http), seen, metrics, slept


def reply(name: str) -> httpx.Response:
    return httpx.Response(200, json=fixture(name))


# ---- the request -------------------------------------------------------------------------------


def test_the_key_is_the_api_key_parameter_of_every_call() -> None:
    rest, seen, _, _ = make(lambda r: reply("root.json"))
    rest.get_route("")
    (request,) = seen
    assert request.url.params["api_key"] == KEY
    assert str(request.url).startswith("https://api.eia.gov/v2/?")


def test_a_blank_key_is_refused_at_construction() -> None:
    for blank in ("", "  "):
        with pytest.raises(ValueError, match="api_key"):
            EiaRestClient(blank)


def test_a_data_request_uses_the_documented_parameter_names() -> None:
    rest, seen, _, _ = make(lambda r: reply("retail_sales_data.json"))
    rest.get_data_page(
        "electricity/retail-sales",
        frequency="monthly",
        columns=["price"],
        facets={"stateid": ["CO"], "sectorid": ["RES"]},
        start="2021-09",
        end="2022-01",
        descending=False,
    )
    params = seen[0].url.params
    assert seen[0].url.path == "/v2/electricity/retail-sales/data"
    assert params["frequency"] == "monthly" and params.get_list("data[]") == ["price"]
    assert params.get_list("facets[stateid][]") == ["CO"]
    assert params.get_list("facets[sectorid][]") == ["RES"]
    assert (params["start"], params["end"]) == ("2021-09", "2022-01")
    assert params["sort[0][column]"] == "period" and params["sort[0][direction]"] == "asc"
    assert (params["offset"], params["length"]) == ("0", "5000")


def test_several_values_of_one_facet_are_repeated_parameters() -> None:
    rest, seen, _, _ = make(lambda r: reply("retail_sales_data.json"))
    rest.get_data_page(
        "electricity/retail-sales",
        frequency="monthly",
        columns=["price", "sales"],
        facets={"stateid": ["CO", "UT"]},
    )
    params = seen[0].url.params
    assert params.get_list("facets[stateid][]") == ["CO", "UT"]
    assert params.get_list("data[]") == ["price", "sales"]
    assert params["sort[0][direction]"] == "desc"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"route": "../etc/passwd"},
        {"route": "a b"},
        {"route": "electricity/retail-sales?x=1"},
        {"route": ""},
        {"frequency": "monthly&x=1"},
        {"columns": []},
        {"columns": ["price&x"]},
        {"facets": {"state id": ["CO"]}},
        {"facets": {"stateid": []}},
        {"length": 0},
        {"length": 5001},
        {"offset": -1},
    ],
)
def test_a_malformed_data_request_is_refused_before_any_call(kwargs: dict[str, Any]) -> None:
    rest, seen, _, _ = make(lambda r: reply("retail_sales_data.json"))
    args: dict[str, Any] = {
        "route": "electricity/retail-sales",
        "frequency": "monthly",
        "columns": ["price"],
    }
    args.update(kwargs)
    route = args.pop("route")
    with pytest.raises(ValueError):
        rest.get_data_page(route, **args)
    assert seen == []


# ---- reading -----------------------------------------------------------------------------------


def test_a_route_describes_its_frequencies_facets_and_columns_with_units() -> None:
    rest, _, _, _ = make(lambda r: reply("retail_sales_route.json"))
    route = rest.get_route("electricity/retail-sales")
    assert [f.id for f in route.frequency] == ["monthly", "quarterly", "annual"]
    assert route.data["price"].units == "cents per kilowatthour"
    assert route.startPeriod == "2001-01" and route.defaultDateFormat == "YYYY-MM"


def test_the_root_lists_child_routes() -> None:
    rest, _, _, _ = make(lambda r: reply("root.json"))
    assert rest.get_route("").routes == [{"id": "retail-sales", "name": "Retail sales"}]


def test_a_data_page_carries_the_total_the_format_and_the_rows() -> None:
    rest, _, _, _ = make(lambda r: reply("retail_sales_data.json"))
    page = rest.get_data_page("electricity/retail-sales", frequency="monthly", columns=["price"])
    assert (page.total_rows, page.dateFormat, page.frequency) == (5, "YYYY-MM", "monthly")
    assert len(page.data) == 5 and page.data[0]["period"] == "2021-09"


def test_total_may_be_a_string_or_a_number() -> None:
    body = fixture("retail_sales_data.json")
    body["response"]["total"] = 5
    assert parse_data(body).total_rows == 5


def test_an_envelope_without_a_response_is_schema_drift() -> None:
    with pytest.raises(ProviderSchemaDrift):
        parse_data({"nothing": 1})
    body = fixture("retail_sales_data.json")
    del body["response"]["dateFormat"]
    with pytest.raises(ProviderSchemaDrift) as raised:
        parse_data(body)
    assert "dateFormat" in str(raised.value)


def test_unknown_keys_in_the_envelope_are_tolerated_but_not_read() -> None:
    body = fixture("retail_sales_data.json")
    body["ExcelAddInVersion"] = "2.1.0"
    body["response"]["somethingNew"] = {"x": 1}
    assert parse_data(body).total_rows == 5


def test_metadata_with_a_wrong_type_is_schema_drift() -> None:
    body = fixture("retail_sales_route.json")
    body["response"]["frequency"] = "monthly"
    with pytest.raises(ProviderSchemaDrift):
        parse_metadata(body)


# ---- paging ------------------------------------------------------------------------------------


def paged(total: int, per_page: int):  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        count = max(0, min(per_page, total - offset))
        body = fixture("retail_sales_data.json")
        body["response"]["total"] = str(total)
        body["response"]["data"] = [
            {"period": f"2000-{(offset + i) % 12 + 1:02d}", "price": str(offset + i)}
            for i in range(count)
        ]
        return httpx.Response(200, json=body)

    return handler


def test_a_big_answer_is_paged_with_offset_until_total_is_reached() -> None:
    rest, seen, _, _ = make(paged(total=12, per_page=5))
    first, rows = rest.get_data("electricity/retail-sales", frequency="monthly", columns=["price"])
    assert [r["price"] for r in rows] == [str(i) for i in range(12)]
    assert [r.url.params["offset"] for r in seen] == ["0", "5", "10"]
    assert first.total_rows == 12


def test_a_total_that_the_pages_never_reach_raises_instead_of_looping() -> None:
    rest, seen, _, _ = make(paged(total=10, per_page=0))
    with pytest.raises(EiaApiError, match="rows promised"):
        rest.get_data("electricity/retail-sales", frequency="monthly", columns=["price"])
    assert len(seen) == 1


def test_a_page_that_comes_back_empty_part_way_raises() -> None:
    answers = [paged(10, 5), paged(10, 0)]
    rest, seen, _, _ = make(lambda r: answers[0 if len(seen) == 1 else 1](r))
    with pytest.raises(EiaApiError, match="5 fetched"):
        rest.get_data("electricity/retail-sales", frequency="monthly", columns=["price"])
    assert len(seen) == 2


def test_the_page_count_is_bounded() -> None:
    assert MAX_PAGES == 200 and MAX_ROWS_PER_REQUEST == 5000
    rest, seen, _, _ = make(paged(total=MAX_PAGES * 2 + 5, per_page=2))
    with pytest.raises(EiaApiError, match="rows promised"):
        rest.get_data("electricity/retail-sales", frequency="monthly", columns=["price"])
    assert len(seen) == MAX_PAGES


# ---- errors ------------------------------------------------------------------------------------


def test_an_error_body_with_its_status_raises_with_eias_own_message() -> None:
    rest, _, _, slept = make(
        lambda r: httpx.Response(400, json=fixture("error_bad_frequency.json"))
    )
    with pytest.raises(EiaApiError) as raised:
        rest.get_data_page("electricity/retail-sales", frequency="millenially", columns=["price"])
    assert raised.value.code == 400 and "millenially" in raised.value.message
    assert slept == [] and KEY not in str(raised.value)


def test_an_error_body_on_a_200_is_still_an_error() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(200, json=fixture("error_bad_frequency.json")))
    with pytest.raises(EiaApiError) as raised:
        rest.get_route("electricity")
    assert raised.value.code == 400


def test_a_throttled_key_is_reported_with_the_wait_and_not_retried() -> None:
    rest, seen, _, slept = make(
        lambda r: httpx.Response(
            429, headers={"retry-after": "30"}, json={"error": "slow down", "code": 429}
        )
    )
    with pytest.raises(EiaApiError) as raised:
        rest.get_route("electricity")
    assert raised.value.retry_after_seconds == 30.0 and len(seen) == 1 and slept == []


def test_an_http_error_without_a_body_names_the_status_only() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(404, text="<html>nope</html>"))
    with pytest.raises(EiaApiError) as raised:
        rest.get_route("electricity")
    assert str(raised.value) == "EIA error 404: HTTP 404" and KEY not in repr(raised.value)


def test_a_5xx_is_retried_on_the_schedule() -> None:
    answers = [httpx.Response(503), reply("root.json")]
    rest, seen, _, slept = make(lambda r: answers.pop(0))
    rest.get_route("")
    assert len(seen) == 2 and slept == [1.0]


@pytest.mark.parametrize("body", ["not json", "[1, 2]"])
def test_a_body_that_is_not_a_json_object_is_a_parse_error(body: str) -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(200, text=body))
    with pytest.raises(EiaApiError) as raised:
        rest.get_route("")
    assert raised.value.code == "PARSE"


# ---- mapping -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        ("2021", date(2021, 1, 1)),
        ("2021-09", date(2021, 9, 1)),
        ("2021-Q1", date(2021, 1, 1)),
        ("2021-Q2", date(2021, 4, 1)),
        ("2021-Q4", date(2021, 10, 1)),
        ("2021-09-15", date(2021, 9, 15)),
        (" 2021-09 ", date(2021, 9, 1)),
    ],
)
def test_a_period_starts_on_its_first_day(period: str, expected: date) -> None:
    assert period_start(period) == expected


@pytest.mark.parametrize(
    "bad", ["", "21", "2021-13", "2021-00", "2021-Q0", "2021-Q5", "2021-09-15T04", "Sep 2021"]
)
def test_an_unknown_period_form_raises(bad: str) -> None:
    with pytest.raises(ValueError, match="period"):
        period_start(bad)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("13.31", 13.31),
        (13, 13.0),
        (1.5, 1.5),
        ("1,234.5", 1234.5),
        (None, None),
        ("NA", None),
        ("", None),
        ("--", None),
    ],
)
def test_values_and_the_markers_for_missing(raw: object, expected: float | None) -> None:
    assert parse_value(raw) == expected


@pytest.mark.parametrize("bad", [True, "about five", "1.2.3"])
def test_a_value_that_is_not_a_number_or_a_known_marker_raises(bad: object) -> None:
    with pytest.raises(ValueError):
        parse_value(bad)


def test_rows_become_observations_with_explicit_missing_values() -> None:
    rows = fixture("retail_sales_data.json")["response"]["data"]
    observations = map_rows(
        rows,
        series_id="EIA_CO_RES_PRICE",
        value_column="price",
        unit="cents/kWh",
        retrieved_at=TODAY,
    )
    assert [(o.observation_date, o.value) for o in observations] == [
        (date(2021, 9, 1), 13.31),
        (date(2021, 10, 1), 13.12),
        (date(2021, 11, 1), None),
        (date(2021, 12, 1), None),
        (date(2022, 1, 1), 13.5),
    ]
    assert all(o.source == "eia" and o.series_id == "EIA_CO_RES_PRICE" for o in observations)
    assert all(
        o.vintage_start == TODAY and o.vintage_end == date(9999, 12, 31) for o in observations
    )
    assert {o.unit for o in observations} == {"cents/kWh"}


def test_a_row_without_a_period_or_the_asked_for_column_raises() -> None:
    with pytest.raises(ValueError, match="no period"):
        map_rows(
            [{"price": "1"}], series_id="s", value_column="price", unit="u", retrieved_at=TODAY
        )
    with pytest.raises(ValueError, match="'sales'"):
        map_rows(
            [{"period": "2021"}], series_id="s", value_column="sales", unit="u", retrieved_at=TODAY
        )


# ---- the facade --------------------------------------------------------------------------------


def two_step(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/data"):
        return reply("retail_sales_data.json")
    return reply("retail_sales_route.json")


def test_a_series_takes_its_unit_from_the_routes_own_metadata() -> None:
    rest, seen, _, _ = make(two_step)
    provider = EiaEnergyDataProvider(KEY, rest_client=rest)
    with provider:
        observations = provider.get_series(
            "electricity/retail-sales",
            series_id="EIA_CO_RES_PRICE",
            value_column="price",
            frequency="monthly",
            facets={"stateid": ["CO"], "sectorid": ["RES"]},
            retrieved_at=TODAY,
        )
    assert len(observations) == 5 and {o.unit for o in observations} == {"cents per kilowatthour"}
    assert [r.url.path for r in seen] == [
        "/v2/electricity/retail-sales",
        "/v2/electricity/retail-sales/data",
    ]
    assert seen[1].url.params["sort[0][direction]"] == "asc"


def test_a_column_the_route_does_not_have_fails_before_any_rows_are_fetched() -> None:
    rest, seen, _, _ = make(two_step)
    provider = EiaEnergyDataProvider(KEY, rest_client=rest)
    with pytest.raises(ValueError, match="no data column 'nope'"):
        provider.get_series(
            "electricity/retail-sales",
            series_id="s",
            value_column="nope",
            frequency="monthly",
            retrieved_at=TODAY,
        )
    assert len(seen) == 1


def test_describe_returns_the_route_metadata() -> None:
    rest, _, _, _ = make(lambda r: reply("retail_sales_route.json"))
    assert EiaEnergyDataProvider(KEY, rest_client=rest).describe("electricity/retail-sales").name


# ---- limits, health, secrecy -------------------------------------------------------------------


def test_a_default_client_limits_itself_to_two_requests_a_second() -> None:
    assert EIA_SAFE_REQUESTS_PER_MINUTE == 120
    rest = EiaRestClient(KEY, transport=httpx.MockTransport(lambda r: reply("root.json")))
    limiter = rest._client.rate_limiter  # noqa: SLF001
    assert limiter is not None and limiter.available() == 4  # a burst of four, well under five
    rest.close()


def test_health_reads_the_root_once_and_reports_eias_message_on_an_error_without_the_key() -> None:
    rest, seen, _, slept = make(lambda r: reply("root.json"))
    assert EiaEnergyDataProvider(KEY, rest_client=rest).health().status == "UP"
    assert len(seen) == 1

    rest, seen, _, slept = make(
        lambda r: httpx.Response(403, json={"error": "API_KEY_INVALID", "code": 403})
    )
    result = rest.health()
    assert result.status == "DOWN" and "API_KEY_INVALID" in (result.error or "")
    assert KEY not in (result.error or "") and len(seen) == 1 and slept == []


def test_health_does_not_retry_a_5xx() -> None:
    rest, seen, _, slept = make(lambda r: httpx.Response(503))
    assert rest.health().status == "DOWN" and len(seen) == 1 and slept == []


def test_the_key_never_reaches_the_metrics() -> None:
    rest, _, metrics, _ = make(lambda r: reply("root.json"))
    rest.get_route("")
    text = metrics.render_prometheus() + repr(metrics.snapshot())
    assert KEY not in text and "api.eia.gov" not in text
    assert metrics.get("data_provider_requests_total", provider="eia", status="200") == 1


def test_a_400_without_an_error_body_is_still_an_error() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(400, json={"response": {"data": []}}))
    with pytest.raises(EiaApiError) as raised:
        rest.get_route("electricity")
    assert raised.value.code == 400 and raised.value.message == "HTTP 400"
