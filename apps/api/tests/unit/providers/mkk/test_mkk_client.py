"""The MKK "KAP VYK API" client (M0.25) against the specification MKK publishes.

``tests/fixtures/data/mkk/vyk_openapi_0.0.1.json`` is the OpenAPI document downloaded on 2026-11-03
from https://apigwdev.mkk.com.tr/api/vyk?openapi (linked from the public portal page). The
contract tests compare the client and the models with it, so a change in the vendor's document that
is saved over this fixture shows up as a failing test. The response bodies in the behaviour tests
are built from the document's schemas with invented values. No request is made to MKK.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.data_sources.providers.mkk import MkkKapService
from trading_platform.data_sources.providers.mkk import models as m
from trading_platform.data_sources.providers.mkk.rest import (
    BASE_URL,
    DISCLOSURES_PER_PAGE,
    MKK_FREE_PLAN_CALLS_PER_MINUTE,
    MKK_RETRY_POLICY,
    MKK_SAFE_CALLS_PER_MINUTE,
    MkkApiError,
    MkkRestClient,
    basic_header,
)
from trading_platform.data_sources.raw_model import ProviderSchemaDrift

SPEC = json.loads(
    (
        Path(__file__).resolve().parents[3] / "fixtures" / "data" / "mkk" / "vyk_openapi_0.0.1.json"
    ).read_text(encoding="utf-8")
)
USER, KEY = "portal-user", "MKK-KEY-DO-NOT-LEAK-0123456789"


def make(handler):  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    slept: list[float] = []
    metrics = DataMetrics()

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = ProviderHttp(
        provider="mkk_test",
        transport=httpx.MockTransport(recording),
        metrics=metrics,
        sleep=slept.append,
        jitter=lambda: 0.0,
        retry=MKK_RETRY_POLICY,
    )
    return MkkRestClient(USER, KEY, http=http), seen, metrics, slept


def json_ok(body: Any) -> httpx.Response:
    return httpx.Response(200, json=body)


# ---- the client against the vendor's specification ---------------------------------------------


def test_the_specification_is_the_one_this_client_was_built_from() -> None:
    assert SPEC["openapi"] == "3.0.3" and SPEC["info"]["title"] == "KAP VYK API"
    assert SPEC["servers"] == [{"url": BASE_URL}]
    assert SPEC["components"]["securitySchemes"] == {
        "basicAuth": {"type": "http", "scheme": "basic"}
    }


def test_the_operations_of_the_spec_are_exactly_the_services_m025_lists() -> None:
    spec_paths = {path.strip("/").split("/")[0] for path in SPEC["paths"]}
    assert spec_paths == {service.value for service in MkkKapService}
    methods = {"get", "put", "post", "delete", "patch", "head", "options"}
    assert all({k for k in ops if k in methods} == {"get"} for ops in SPEC["paths"].values())


EXERCISE: dict[str, Any] = {
    "/members": lambda c: c.members(),
    "/memberSecurities": lambda c: c.member_securities(),
    "/memberDetail/{id}": lambda c: c.member_detail("123"),
    "/lastDisclosureIndex": lambda c: c.last_disclosure_index(),
    "/funds": lambda c: c.funds(fund_state=["A", "B"], fund_class=["X"], fund_type=["Y"]),
    "/fundDetail/{id}": lambda c: c.fund_detail("77"),
    "/downloadAttachment/{id}": lambda c: c.download_attachment("att-1"),
    "/disclosures": lambda c: c.disclosures(
        "100", disclosure_types="FR", disclosure_class="ODA", company_ids=["1", "2"]
    ),
    "/disclosureDetail/{disclosureIndex}": lambda c: c.disclosure_detail(
        "100", file_type="html", sub_report="5"
    ),
    "/caEventStatus": lambda c: c.ca_event_status("9"),
    "/blockedDisclosures": lambda c: c.blocked_disclosures(),
}


def test_every_operation_of_the_spec_has_a_client_method_and_none_is_left_out() -> None:
    assert set(EXERCISE) == set(SPEC["paths"])


@pytest.mark.parametrize("path", sorted(SPEC["paths"]))
def test_each_method_calls_its_path_with_the_parameters_the_spec_names(path: str) -> None:
    rest, seen, _, _ = make(lambda r: json_ok({} if path != "/downloadAttachment/{id}" else None))
    # downloadAttachment returns bytes; the others get an empty object, which parses (all optional)
    try:
        EXERCISE[path](rest)
    except (TypeError, ProviderSchemaDrift):
        pass
    (request,) = seen
    operation = SPEC["paths"][path]["get"]
    wanted = {p["name"] for p in operation.get("parameters", []) if p["in"] == "query"}
    path_names = {p["name"] for p in operation.get("parameters", []) if p["in"] == "path"}
    assert wanted <= set(request.url.params.keys())
    assert set(request.url.params.keys()) <= wanted  # nothing the spec does not name
    for name in path_names:
        assert "{" + name + "}" in path
    assert request.method == "GET"
    expected_path = "/api/vyk/" + path.strip("/").split("/")[0]
    assert request.url.path.startswith(expected_path)


def test_the_required_parameters_of_the_spec_are_required_by_the_client() -> None:
    rest, seen, _, _ = make(lambda r: json_ok([]))
    with pytest.raises(TypeError):
        rest.disclosures()  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        rest.disclosure_detail("100")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        rest.ca_event_status()  # type: ignore[call-arg]
    assert seen == []


# the models against the spec's property lists
MODELS = {
    "VykErrorResponse": m.VykError,
    "MemberInfo": m.MemberInfo,
    "CompanyInfo": m.CompanyInfo,
    "MemberSecuritiesResponse": m.MemberSecuritiesResponse,
    "MemberSecurity": m.MemberSecurity,
    "CompanyDetailResponse": m.DetailResponse,
    "FundDetailResponse": m.DetailResponse,
    "LastDisclosureIndexResponse": m.LastDisclosureIndex,
    "FundInfo": m.FundInfo,
    "DisclosureInfoResponse": m.DisclosureInfo,
    "AttachmentUrls": m.AttachmentUrl,
    "DisclosureByIdResponse": m.DisclosureDetail,
    "FlatData": m.FlatData,
    "HtmlMessages": m.HtmlMessage,
    "Period": m.Bilingual,
    "Presentation": m.FlatData,
    "RelatedStock": m.RelatedStock,
    "Subject": m.Bilingual,
    "Summary": m.Bilingual,
    "CAProcessStatus": m.CaProcessStatus,
}


@pytest.mark.parametrize("schema", sorted(MODELS))
def test_a_model_has_exactly_the_properties_the_spec_lists(schema: str) -> None:
    spec_props = set(SPEC["components"]["schemas"][schema].get("properties", {}))
    model = MODELS[schema]
    assert set(model.model_fields) >= spec_props
    if schema != "CompanyDetailResponse":  # the shared detail model also holds the fund's codeKey
        assert set(model.model_fields) == spec_props or schema == "FundDetailResponse"


def test_every_schema_of_the_spec_is_accounted_for() -> None:
    assert set(SPEC["components"]["schemas"]) == set(MODELS) | {"AuthResponse", "BlockedBase"}


def test_every_property_of_the_spec_is_optional_so_every_model_field_is() -> None:
    for name, schema in SPEC["components"]["schemas"].items():
        assert schema.get("required", []) == [], name
    for model in set(MODELS.values()):
        assert all(not f.is_required() for f in model.model_fields.values()), model


# ---- authentication ----------------------------------------------------------------------------


def test_credentials_are_sent_as_http_basic_in_a_header_never_in_the_url() -> None:
    rest, seen, _, _ = make(lambda r: json_ok({"lastDisclosureIndex": "123"}))
    rest.last_disclosure_index()
    (request,) = seen
    assert request.headers["Authorization"] == "Basic " + base64.b64encode(
        f"{USER}:{KEY}".encode()
    ).decode("ascii")
    assert KEY not in str(request.url)
    assert basic_header("a", "b") == {"Authorization": "Basic YTpi"}


def test_blank_credentials_are_refused_at_construction() -> None:
    for user, key in (("", KEY), (USER, ""), ("  ", KEY), (USER, "  ")):
        with pytest.raises(ValueError, match="both required"):
            MkkRestClient(user, key)


# ---- reading -----------------------------------------------------------------------------------


def test_a_list_endpoint_accepts_an_array_or_the_single_object_the_spec_types() -> None:
    row = {"id": "1", "title": "ACME A.S.", "stockCode": "ACME", "memberType": "IGS"}
    rest, _, _, _ = make(lambda r: json_ok([row, dict(row, id="2")]))
    assert [x.id for x in rest.members()] == ["1", "2"]
    rest, _, _, _ = make(lambda r: json_ok(row))
    assert [x.stockCode for x in rest.members()] == ["ACME"]


def test_member_securities_reads_the_nested_member_and_securities() -> None:
    body = {
        "member": {"id": "1", "sirketUnvan": "ACME A.S.", "kayitliSermayeTavani": 1000000000},
        "securities": [
            {"isin": "TRAACME00019", "borsaKodu": "ACME", "borsadaIslemeAcik": True, "capital": 1.5}
        ],
    }
    rest, _, _, _ = make(lambda r: json_ok(body))
    (result,) = rest.member_securities()
    assert result.member is not None and result.member.sirketUnvan == "ACME A.S."
    assert result.securities is not None and result.securities[0].borsadaIslemeAcik is True


def test_details_keep_the_free_form_value_object_as_it_is() -> None:
    body = {"nameTr": "Şirket", "nameEn": "Company", "key": "k", "value": {"a": [1, 2], "b": None}}
    rest, _, _, _ = make(lambda r: json_ok(body))
    assert rest.member_detail("123").value == {"a": [1, 2], "b": None}
    assert rest.member_detail("123").nameTr == "Şirket"  # Turkish text survives intact


def test_disclosure_detail_reads_the_nested_subject_period_and_attachments() -> None:
    body = {
        "disclosureIndex": "100",
        "senderTitle": "ACME A.S.",
        "subject": {"tr": "Özel Durum Açıklaması", "en": "Material Event Disclosure"},
        "period": {"tr": "Yıllık", "en": "Annual"},
        "time": "03.11.2026 09:15:00",
        "link": "https://www.kap.org.tr/tr/Bildirim/100",
        "attachmentUrls": [{"url": "att-1", "fileName": "rapor.pdf"}],
        "relatedStocks": [{"code": "ACME"}],
        "flatData": [{"id": "f1", "content": {"x": 1}}],
        "htmlMessages": [{"id": "h1", "tr": "<p>x</p>", "en": "<p>x</p>"}],
    }
    rest, seen, _, _ = make(lambda r: json_ok(body))
    detail = rest.disclosure_detail("100", file_type="data")
    assert detail.subject is not None and detail.subject.tr == "Özel Durum Açıklaması"
    assert detail.attachmentUrls is not None and detail.attachmentUrls[0].fileName == "rapor.pdf"
    assert seen[0].url.params["fileType"] == "data" and "subReportList" not in seen[0].url.params


def test_an_attachment_is_returned_byte_for_byte() -> None:
    payload = b"%PDF-1.7\x00\xff binary"
    rest, _, _, _ = make(lambda r: httpx.Response(200, content=payload))
    assert rest.download_attachment("att-1") == payload


def test_repeated_array_parameters_are_sent_as_explode_form() -> None:
    rest, seen, _, _ = make(lambda r: json_ok([]))
    rest.funds(fund_state=["ACTIVE", "CLOSED"])
    assert seen[0].url.params.get_list("fundState") == ["ACTIVE", "CLOSED"]
    assert "fundClass" not in seen[0].url.params
    rest.disclosures("5", company_ids=["1", "2"])
    assert seen[1].url.params.get_list("companyId") == ["1", "2"]


def test_a_field_the_spec_does_not_have_is_schema_drift_naming_it() -> None:
    rest, _, _, _ = make(lambda r: json_ok([{"id": "1", "brandNew": "SECRET-VALUE"}]))
    with pytest.raises(ProviderSchemaDrift) as raised:
        rest.members()
    assert "brandNew" in str(raised.value) and "SECRET-VALUE" not in str(raised.value)


def test_a_field_of_the_wrong_type_is_drift() -> None:
    rest, _, _, _ = make(lambda r: json_ok([{"id": 1}]))
    with pytest.raises(ProviderSchemaDrift):
        rest.members()


# ---- argument checks ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["", "abc", "1234567890123456", "12 3", "../1", "1;2"])
def test_a_disclosure_index_must_match_the_specs_pattern(bad: str) -> None:
    rest, seen, _, _ = make(lambda r: json_ok([]))
    with pytest.raises(ValueError, match="disclosure_index"):
        rest.disclosures(bad)
    with pytest.raises(ValueError, match="disclosure_index"):
        rest.disclosure_detail(bad, file_type="html")
    assert seen == []


@pytest.mark.parametrize("bad", ["", "pdf", "HTML", "html,data", "xml"])
def test_the_file_type_is_html_or_data(bad: str) -> None:
    rest, seen, _, _ = make(lambda r: json_ok({}))
    with pytest.raises(ValueError, match="file_type"):
        rest.disclosure_detail("100", file_type=bad)
    assert seen == []


@pytest.mark.parametrize("bad", ["", "a/b", "a b", "..", ".hidden", "x?y", "a" * 65])
def test_an_id_in_a_path_is_a_plain_token(bad: str) -> None:
    rest, seen, _, _ = make(lambda r: json_ok({}))
    for call in (rest.member_detail, rest.fund_detail, rest.download_attachment):
        with pytest.raises(ValueError, match="id must be"):
            call(bad)
    assert seen == []


def test_a_blank_process_reference_is_refused() -> None:
    rest, seen, _, _ = make(lambda r: json_ok([]))
    with pytest.raises(ValueError, match="process_ref_id"):
        rest.ca_event_status("  ")
    assert seen == []


# ---- paging ------------------------------------------------------------------------------------


def page(first: int, count: int) -> list[dict[str, str]]:
    return [{"disclosureIndex": str(first + i), "disclosureType": "FR"} for i in range(count)]


def test_iter_disclosures_pages_by_the_last_index_plus_one_until_a_short_page() -> None:
    pages = {"100": page(100, 50), "150": page(150, 50), "200": page(200, 7)}
    rest, seen, _, _ = make(lambda r: json_ok(pages[r.url.params["disclosureIndex"]]))
    rows = list(rest.iter_disclosures("100"))
    assert [r.disclosureIndex for r in rows][:2] == ["100", "101"] and len(rows) == 107
    assert [r.url.params["disclosureIndex"] for r in seen] == ["100", "150", "200"]


def test_iter_disclosures_stops_on_an_empty_page_and_at_the_page_bound() -> None:
    rest, seen, _, _ = make(lambda r: json_ok([]))
    assert list(rest.iter_disclosures("100")) == [] and len(seen) == 1
    rest, seen, _, _ = make(lambda r: json_ok(page(int(r.url.params["disclosureIndex"]), 50)))
    assert len(list(rest.iter_disclosures("1", max_pages=3))) == 150 and len(seen) == 3


def test_iter_disclosures_passes_its_filters_on_every_page() -> None:
    rest, seen, _, _ = make(lambda r: json_ok(page(int(r.url.params["disclosureIndex"]), 50)))
    list(rest.iter_disclosures("1", max_pages=2, disclosure_types="FR", company_ids=["9"]))
    assert all(s.url.params["disclosureTypes"] == "FR" for s in seen)
    assert all(s.url.params.get_list("companyId") == ["9"] for s in seen)


def test_a_row_without_an_index_ends_the_paging() -> None:
    rows = [{"disclosureType": "FR"}] * DISCLOSURES_PER_PAGE
    rest, seen, _, _ = make(lambda r: json_ok(rows))
    assert len(list(rest.iter_disclosures("1"))) == 50 and len(seen) == 1


# ---- errors, limits, health --------------------------------------------------------------------


def test_an_error_body_is_read_as_the_specs_vyk_error_response() -> None:
    rest, _, _, slept = make(
        lambda r: httpx.Response(
            400, json={"code": "VYK-001", "message": "Invalid disclosureIndex"}
        )
    )
    with pytest.raises(MkkApiError) as raised:
        rest.last_disclosure_index()
    assert (raised.value.status, raised.value.code) == (400, "VYK-001")
    assert "Invalid disclosureIndex" in raised.value.message and KEY not in str(raised.value)
    assert slept == []


def test_a_429_is_the_throttle_and_is_not_retried_in_place() -> None:
    rest, seen, _, slept = make(lambda r: httpx.Response(429, headers={"retry-after": "37"}))
    with pytest.raises(MkkApiError) as raised:
        rest.members()
    assert raised.value.status == 429 and raised.value.retry_after_seconds == 37.0
    assert len(seen) == 1 and slept == []


def test_a_500_is_retried_on_the_schedule_then_reported() -> None:
    answers = [httpx.Response(503), json_ok({"lastDisclosureIndex": "9"})]
    rest, seen, _, slept = make(lambda r: answers.pop(0))
    assert rest.last_disclosure_index().lastDisclosureIndex == "9"
    assert len(seen) == 2 and slept == [1.0]


def test_an_error_that_is_not_json_names_the_status_only() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(502, text="<html>bad gateway</html>"))
    with pytest.raises(MkkApiError) as raised:
        rest._get("members")  # noqa: SLF001 - the raw call, before the retry exhausts below
    assert raised.value.message == "HTTP 502"


def test_a_body_that_is_not_json_is_a_parse_error() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(200, text="not json"))
    with pytest.raises(MkkApiError) as raised:
        rest.members()
    assert raised.value.status == "PARSE"


def test_the_adapter_stays_under_the_portals_free_plan() -> None:
    assert MKK_FREE_PLAN_CALLS_PER_MINUTE == 6 and MKK_SAFE_CALLS_PER_MINUTE == 5
    rest = MkkRestClient(USER, KEY, transport=httpx.MockTransport(lambda r: json_ok({})))
    limiter = rest._client.rate_limiter  # noqa: SLF001
    assert limiter is not None and limiter.available() == 2
    rest.close()


def test_health_is_one_last_index_call_and_reports_the_gateways_message_without_the_key() -> None:
    rest, seen, _, _ = make(lambda r: json_ok({"lastDisclosureIndex": "9"}))
    assert rest.health().status == "UP" and len(seen) == 1

    rest, seen, _, slept = make(
        lambda r: httpx.Response(401, json={"code": "401", "message": "bad"})
    )
    result = rest.health()
    assert (
        result.status == "DOWN"
        and "bad" in (result.error or "")
        and KEY not in (result.error or "")
    )
    assert len(seen) == 1 and slept == []


def test_the_key_and_the_user_never_reach_the_metrics() -> None:
    rest, _, metrics, _ = make(lambda r: json_ok({"lastDisclosureIndex": "9"}))
    rest.last_disclosure_index()
    text = metrics.render_prometheus() + repr(metrics.snapshot())
    assert KEY not in text and USER not in text and "mkk.com.tr" not in text
    assert metrics.get("data_provider_requests_total", provider="mkk_test", status="200") == 1


def test_a_full_page_whose_last_index_is_not_a_number_ends_the_paging() -> None:
    rows = [{"disclosureIndex": str(i)} for i in range(49)] + [{"disclosureIndex": "not-a-number"}]
    rest, seen, _, _ = make(lambda r: json_ok(rows))
    assert len(list(rest.iter_disclosures("1"))) == 50 and len(seen) == 1


def test_a_long_error_message_is_cut_to_300_characters() -> None:
    rest, _, _, _ = make(lambda r: httpx.Response(400, json={"code": "X", "message": "m" * 1000}))
    with pytest.raises(MkkApiError) as raised:
        rest.members()
    assert len(raised.value.message) == 300


def test_health_does_not_retry_a_5xx() -> None:
    rest, seen, _, slept = make(lambda r: httpx.Response(503))
    assert rest.health().status == "DOWN" and len(seen) == 1 and slept == []
