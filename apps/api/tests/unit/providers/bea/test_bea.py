"""The BEA adapter (M0.12), against the structures in BEA's API user guide (April 20, 2026).

The fixtures under ``tests/fixtures/data/bea`` are the guide's documented examples (dataset list,
the two error shapes) and a NIPA result built from the guide's NIPA appendix with invented values.
No request is made to BEA.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.data_sources.providers.bea.client import BeaMacroDataProvider
from trading_platform.data_sources.providers.bea.mapper import (
    map_nipa_row,
    parse_value,
    period_start,
)
from trading_platform.data_sources.providers.bea.models import BeaNipaRow, split_results
from trading_platform.data_sources.providers.bea.rest import (
    BASE_URL,
    BEA_SAFE_REQUESTS_PER_MINUTE,
    BeaApiError,
    BeaRestClient,
    BeaThrottled,
)
from trading_platform.data_sources.raw_model import ProviderSchemaDrift

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "bea"
KEY = "ABCDEF12-3456-7890-ABCD-EF1234567890"
TODAY = date(2026, 11, 3)


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def client(
    handler, **kwargs
) -> tuple[BeaRestClient, list[httpx.Request], DataMetrics, list[float]]:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    slept: list[float] = []
    metrics = DataMetrics()

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = ProviderHttp(
        provider="bea",
        transport=httpx.MockTransport(recording),
        metrics=metrics,
        sleep=slept.append,
        jitter=lambda: 0.0,
        retry=kwargs.pop("retry", None)
        or __import__(
            "trading_platform.data_sources.providers.bea.rest", fromlist=["BEA_RETRY_POLICY"]
        ).BEA_RETRY_POLICY,
    )
    return BeaRestClient(KEY, http=http), seen, metrics, slept


def ok(name: str) -> httpx.Response:
    return httpx.Response(200, json=fixture(name))


# ---- the request ------------------------------------------------------------------------------


def test_every_call_carries_the_key_the_method_and_json_and_only_get() -> None:
    rest, seen, _, _ = client(lambda r: ok("getdatasetlist.json"))
    rest.get_dataset_list()
    (request,) = seen
    assert request.method == "GET" and str(request.url).startswith(BASE_URL + "?")
    assert request.url.params["UserID"] == KEY
    assert request.url.params["method"] == "GETDATASETLIST"
    assert request.url.params["ResultFormat"] == "JSON"


def test_a_blank_key_is_refused_at_construction() -> None:
    for blank in ("", "   "):
        with pytest.raises(ValueError, match="user_id"):
            BeaRestClient(blank)


def test_the_dataset_list_is_read_as_the_guide_shows_it() -> None:
    rest, _, _, _ = client(lambda r: ok("getdatasetlist.json"))
    datasets = rest.get_dataset_list()
    names = [d.DatasetName for d in datasets]
    assert names[:3] == ["NIPA", "NIUnderlyingDetail", "MNE"] and "Regional" in names
    assert datasets[0].DatasetDescription == "Standard NIPA tables"


def test_parameter_list_and_values_use_their_own_methods_and_arguments() -> None:
    body = {
        "BEAAPI": {
            "Request": fixture("getdatasetlist.json")["BEAAPI"]["Request"],
            "Results": {"Parameter": [{"ParameterName": "TableName"}], "ParamValue": [{"a": "b"}]},
        }
    }
    rest, seen, _, _ = client(lambda r: httpx.Response(200, json=body))
    assert rest.get_parameter_list("NIPA") == [{"ParameterName": "TableName"}]
    assert rest.get_parameter_values("NIPA", "Frequency") == [{"a": "b"}]
    first, second = seen
    assert (
        first.url.params["method"] == "GETPARAMETERLIST"
        and first.url.params["DatasetName"] == "NIPA"
    )
    assert second.url.params["method"] == "GETPARAMETERVALUES"
    assert second.url.params["ParameterName"] == "Frequency"


# ---- NIPA -------------------------------------------------------------------------------------


def test_a_nipa_request_names_the_table_the_frequencies_and_explicit_years() -> None:
    rest, seen, _, _ = client(lambda r: ok("nipa_t10101.json"))
    result = rest.get_nipa("T10101", frequency=["A", "Q"], years=[2024, 2025])
    params = seen[0].url.params
    assert (params["method"], params["DatasetName"], params["TableName"]) == (
        "GETDATA",
        "NIPA",
        "T10101",
    )
    assert params["Frequency"] == "A,Q" and params["Year"] == "2024,2025"
    assert len(result.Data) == 7 and result.Data[0].SeriesCode == "A191RL"


@pytest.mark.parametrize(
    ("table", "frequency", "years"),
    [
        ("", ["A"], [2025]),
        ("T10101;DROP", ["A"], [2025]),
        ("T10101", [], [2025]),
        ("T10101", ["D"], [2025]),
        ("T10101", ["A"], []),
    ],
)
def test_a_nipa_request_that_is_not_well_formed_is_refused_before_any_call(
    table: str, frequency: list[str], years: list[int]
) -> None:
    rest, seen, _, _ = client(lambda r: ok("nipa_t10101.json"))
    with pytest.raises(ValueError):
        rest.get_nipa(table, frequency=frequency, years=years)
    assert seen == []


def test_the_special_all_and_x_values_are_not_offered() -> None:
    rest, seen, _, _ = client(lambda r: ok("nipa_t10101.json"))
    for years in (["ALL"], ["X"], ["2025", "2024"], [True], [1800], [3000]):
        with pytest.raises(ValueError, match="year"):
            rest.get_nipa("T10101", frequency=["A"], years=years)  # type: ignore[arg-type]
    assert seen == []


# ---- errors -----------------------------------------------------------------------------------


def test_an_error_in_the_body_of_a_200_raises_with_bea_own_code_and_text() -> None:
    rest, _, _, _ = client(lambda r: ok("error_invalid_userid.json"))
    with pytest.raises(BeaApiError) as raised:
        rest.get_dataset_list()
    assert raised.value.code == "1" and "Invalid API UserId" in raised.value.description
    assert KEY not in str(raised.value)


def test_error_7_is_the_throttle_and_a_429_carries_retry_after() -> None:
    rest, _, _, _ = client(lambda r: ok("error_throttled.json"))
    with pytest.raises(BeaThrottled) as raised:
        rest.get_dataset_list()
    assert raised.value.retry_after_seconds == 60.0 and raised.value.code == "7"

    rest, seen, _, slept = client(
        lambda r: httpx.Response(
            429, headers={"retry-after": "59"}, json=fixture("error_throttled.json")
        )
    )
    with pytest.raises(BeaThrottled) as raised:
        rest.get_dataset_list()
    assert raised.value.retry_after_seconds == 59.0
    assert len(seen) == 1 and slept == []  # the guide says wait out the timeout; do not retry


def test_a_429_without_retry_after_waits_the_documented_minute() -> None:
    rest, _, _, _ = client(lambda r: httpx.Response(429))
    with pytest.raises(BeaThrottled) as raised:
        rest.get_dataset_list()
    assert raised.value.retry_after_seconds == 60.0


def test_other_http_errors_say_the_status_and_never_the_url_or_key() -> None:
    rest, _, _, _ = client(lambda r: httpx.Response(404))
    with pytest.raises(BeaApiError) as raised:
        rest.get_dataset_list()
    assert raised.value.code == "HTTP" and str(raised.value) == "BEA error HTTP: HTTP 404"
    assert KEY not in repr(raised.value)


def test_a_5xx_is_retried_on_the_schedule_but_a_429_is_not() -> None:
    answers = [httpx.Response(503), ok("getdatasetlist.json")]
    rest, seen, _, slept = client(lambda r: answers.pop(0))
    assert rest.get_dataset_list()
    assert len(seen) == 2 and slept == [1.0]


def test_a_body_that_is_not_json_is_a_parse_error() -> None:
    rest, _, _, _ = client(lambda r: httpx.Response(200, text="<html>maintenance</html>"))
    with pytest.raises(BeaApiError) as raised:
        rest.get_dataset_list()
    assert raised.value.code == "PARSE"


def test_a_body_without_the_beaapi_root_is_refused() -> None:
    with pytest.raises(ValueError, match="BEAAPI"):
        split_results({"wrong": 1})
    with pytest.raises(ValueError, match="not an object"):
        split_results({"BEAAPI": {"Request": {"RequestParam": []}, "Results": []}})


def test_a_dataset_entry_with_an_unknown_key_is_schema_drift() -> None:
    body = fixture("getdatasetlist.json")
    body["BEAAPI"]["Results"]["Dataset"][0]["Surprise"] = "x"
    rest, _, _, _ = client(lambda r: httpx.Response(200, json=body))
    with pytest.raises(ProviderSchemaDrift):
        rest.get_dataset_list()


def test_a_nipa_result_with_an_unknown_row_field_is_schema_drift_naming_the_field() -> None:
    body = fixture("nipa_t10101.json")
    body["BEAAPI"]["Results"]["Data"][0]["Brand_New"] = "SECRET-VALUE"
    rest, _, _, _ = client(lambda r: httpx.Response(200, json=body))
    with pytest.raises(ProviderSchemaDrift) as raised:
        rest.get_nipa("T10101", frequency=["A"], years=[2024])
    assert "Brand_New" in str(raised.value) and "SECRET-VALUE" not in str(raised.value)


def test_the_guides_spelling_of_the_metric_column_is_accepted_too() -> None:
    body = fixture("nipa_t10101.json")
    row = body["BEAAPI"]["Results"]["Data"][0]
    row["Metric_Name"] = row.pop("METRIC_NAME")
    rest, _, _, _ = client(lambda r: httpx.Response(200, json=body))
    assert rest.get_nipa("T10101", frequency=["A"], years=[2024]).Data[0].metric_name


def test_a_missing_metric_column_in_either_spelling_is_drift() -> None:
    body = fixture("nipa_t10101.json")
    del body["BEAAPI"]["Results"]["Data"][0]["METRIC_NAME"]
    rest, _, _, _ = client(lambda r: httpx.Response(200, json=body))
    with pytest.raises(ProviderSchemaDrift):
        rest.get_nipa("T10101", frequency=["A"], years=[2024])


# ---- mapping ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("period", "expected", "frequency"),
    [
        ("2025", date(2025, 1, 1), "A"),
        ("2025Q1", date(2025, 1, 1), "Q"),
        ("2025Q2", date(2025, 4, 1), "Q"),
        ("2025Q3", date(2025, 7, 1), "Q"),
        ("2025Q4", date(2025, 10, 1), "Q"),
        ("2025M09", date(2025, 9, 1), "M"),
        ("2025M9", date(2025, 9, 1), "M"),
        ("2025M12", date(2025, 12, 1), "M"),
    ],
)
def test_a_period_starts_on_its_first_day(period: str, expected: date, frequency: str) -> None:
    assert period_start(period) == (expected, frequency)


@pytest.mark.parametrize(
    "bad", ["", "25", "2025Q5", "2025Q0", "2025M13", "2025M00", "Q1 2025", "2025-01"]
)
def test_an_unknown_period_form_raises(bad: str) -> None:
    with pytest.raises(ValueError, match="TimePeriod"):
        period_start(bad)


@pytest.mark.parametrize(
    ("text", "value"),
    [("2.8", 2.8), ("-0.5", -0.5), ("1,234.5", 1234.5), ("30,507,217", 30507217.0), (" 7 ", 7.0)],
)
def test_a_number_is_read_without_its_thousands_commas(text: str, value: float) -> None:
    assert parse_value(text) == value


@pytest.mark.parametrize("text", ["", "(NA)", "(D)", "(NM)", "(S)", "...", "n.a.", "NA", "  "])
def test_what_bea_prints_instead_of_a_number_is_a_missing_value(text: str) -> None:
    assert parse_value(text) is None


def test_text_that_is_neither_a_number_nor_a_known_marker_raises() -> None:
    with pytest.raises(ValueError):
        parse_value("about 5")


def test_rows_become_canonical_observations() -> None:
    provider_rows = [
        BeaNipaRow.model_validate(r)
        for r in fixture("nipa_t10101.json")["BEAAPI"]["Results"]["Data"]
    ]
    obs = [map_nipa_row(r, retrieved_at=TODAY) for r in provider_rows]
    annual, q1, q2, q3, consumption, level, monthly = obs
    assert (annual.series_id, annual.observation_date, annual.value) == (
        "BEA_NIPA_A191RL_A",
        date(2024, 1, 1),
        2.8,
    )
    assert (q1.series_id, q1.value) == ("BEA_NIPA_A191RL_Q", -0.5)
    assert q2.observation_date == date(2025, 4, 1) and q2.value == 3.8
    assert q3.value is None  # "(NA)": missing stays explicit
    assert consumption.value == 1234.5
    assert level.value == 30507217.0 and level.unit == "Level, millions of dollars x10^6"
    assert monthly.series_id == "BEA_NIPA_A191RC_M" and monthly.unit == "Level, billions x10^9"
    assert annual.unit == "Percent change, annual rate"
    assert all(o.source == "bea" and o.vintage_start == TODAY for o in obs)
    assert all(o.vintage_end == date(9999, 12, 31) for o in obs)


def test_the_same_series_at_two_frequencies_has_two_ids() -> None:
    rows = [
        BeaNipaRow.model_validate(r)
        for r in fixture("nipa_t10101.json")["BEAAPI"]["Results"]["Data"]
    ]
    ids = {map_nipa_row(r, retrieved_at=TODAY).series_id for r in rows if r.SeriesCode == "A191RL"}
    assert ids == {"BEA_NIPA_A191RL_A", "BEA_NIPA_A191RL_Q"}


# ---- the facade -------------------------------------------------------------------------------


def test_the_provider_returns_canonical_observations_and_closes() -> None:
    rest, seen, _, _ = client(lambda r: ok("nipa_t10101.json"))
    provider = BeaMacroDataProvider(KEY, rest_client=rest)
    with provider:
        observations = provider.get_nipa_observations(
            "T10101", frequency=["A", "Q"], years=[2024, 2025], retrieved_at=TODAY
        )
    assert len(observations) == 7 and len(seen) == 1
    with pytest.raises(RuntimeError):  # closed
        rest.get_dataset_list()


# ---- limits, health, secrecy ------------------------------------------------------------------


def test_the_adapter_stays_under_the_published_100_a_minute() -> None:
    assert BEA_SAFE_REQUESTS_PER_MINUTE == 80 < 100


def test_a_default_client_has_its_own_limiter_at_the_safe_rate() -> None:
    default = BeaRestClient(KEY, transport=httpx.MockTransport(lambda r: ok("getdatasetlist.json")))
    limiter = default._client.rate_limiter  # noqa: SLF001
    assert limiter is not None and limiter.available() == BEA_SAFE_REQUESTS_PER_MINUTE
    default.close()


def test_health_is_up_after_a_dataset_list_and_down_on_a_bea_error_with_its_code() -> None:
    rest, seen, _, slept = client(lambda r: ok("getdatasetlist.json"))
    assert BeaMacroDataProvider(KEY, rest_client=rest).health().status == "UP"
    assert len(seen) == 1 and seen[0].url.params["method"] == "GETDATASETLIST"

    rest, seen, _, slept = client(lambda r: ok("error_invalid_userid.json"))
    result = rest.health()
    assert result.status == "DOWN" and result.error is not None
    assert "Invalid API UserId" in result.error and KEY not in result.error
    assert len(seen) == 1 and slept == []


def test_health_does_not_retry_a_5xx() -> None:
    rest, seen, _, slept = client(lambda r: httpx.Response(503))
    result = rest.health()
    assert result.status == "DOWN" and len(seen) == 1 and slept == []


def test_the_key_never_reaches_the_metrics() -> None:
    rest, _, metrics, _ = client(lambda r: ok("getdatasetlist.json"))
    rest.get_dataset_list()
    text = metrics.render_prometheus() + repr(metrics.snapshot())
    assert KEY not in text and "apps.bea.gov" not in text
    assert metrics.get("data_provider_requests_total", provider="bea", status="200") == 1


def test_a_400_is_an_http_error_not_a_body_to_parse() -> None:
    rest, _, _, _ = client(lambda r: httpx.Response(400, json=fixture("getdatasetlist.json")))
    with pytest.raises(BeaApiError) as raised:
        rest.get_dataset_list()
    assert raised.value.code == "HTTP" and "400" in raised.value.description


def _row(**changes: str) -> BeaNipaRow:
    base = fixture("nipa_t10101.json")["BEAAPI"]["Results"]["Data"][0]
    return BeaNipaRow.model_validate({**base, **changes})


def test_a_row_with_no_cl_unit_falls_back_to_its_metric_name() -> None:
    row = _row(CL_UNIT="  ", METRIC_NAME="Fisher Quantity Index")
    assert map_nipa_row(row, retrieved_at=TODAY).unit == "Fisher Quantity Index"


def test_the_multiplier_is_written_as_a_plain_exponent() -> None:
    assert map_nipa_row(_row(UNIT_MULT="06"), retrieved_at=TODAY).unit.endswith("x10^6")
    assert map_nipa_row(_row(UNIT_MULT=" 9 "), retrieved_at=TODAY).unit.endswith("x10^9")
    assert "x10" not in map_nipa_row(_row(UNIT_MULT="0"), retrieved_at=TODAY).unit
