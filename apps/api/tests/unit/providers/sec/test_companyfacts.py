import json
from pathlib import Path

import pytest

from trading_platform.data_sources.providers.sec.companyfacts import (
    companyfacts_url,
    extract_concept_datapoints,
    frame_url,
    parse_companyfacts,
)
from trading_platform.data_sources.raw_model import ProviderSchemaDrift

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "sec"


def test_companyfacts_url_uses_zero_padded_cik() -> None:
    expected = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
    assert companyfacts_url(320193) == expected


def test_frame_url_matches_the_documented_pattern() -> None:
    url = frame_url(
        taxonomy="us-gaap", concept="AccountsPayableCurrent", unit="USD", period="CY2025Q4I"
    )
    assert url == (
        "https://data.sec.gov/api/xbrl/frames/us-gaap/AccountsPayableCurrent/USD/CY2025Q4I.json"
    )


def test_extract_concept_datapoints_reads_the_fixture() -> None:
    payload = json.loads((FIXTURES / "aapl_companyfacts.json").read_text(encoding="utf-8"))
    datapoints = extract_concept_datapoints(payload, taxonomy="us-gaap", concept="Revenues")
    assert len(datapoints) == 1
    dp = datapoints[0]
    assert dp.value == 85_000_000_000
    assert dp.unit == "USD"
    assert dp.period_start == "2026-04-01"
    assert dp.period_end == "2026-06-30"
    assert dp.accession_number == "0000320193-26-000010"


def test_extract_concept_datapoints_rejects_unknown_concept() -> None:
    payload = json.loads((FIXTURES / "aapl_companyfacts.json").read_text(encoding="utf-8"))
    with pytest.raises(KeyError):
        extract_concept_datapoints(payload, taxonomy="us-gaap", concept="NotAThing")


# ---- the whole document is validated, not just the keys we pick (M0.46) ----------------------


def _payload() -> dict:
    return json.loads((FIXTURES / "aapl_companyfacts.json").read_text(encoding="utf-8"))


def _entry(payload: dict) -> dict:
    return payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"][0]


def test_the_fiscal_labels_and_frame_are_carried_not_dropped() -> None:
    payload = _payload()
    _entry(payload)["frame"] = "CY2026Q2"
    (dp,) = extract_concept_datapoints(payload, taxonomy="us-gaap", concept="Revenues")
    assert (dp.fiscal_year, dp.fiscal_period, dp.frame) == (2026, "Q3", "CY2026Q2")


def test_an_entry_key_the_model_does_not_know_raises_naming_it_but_not_its_value() -> None:
    payload = _payload()
    _entry(payload)["restatedBy"] = "SECRET-VALUE"
    with pytest.raises(ProviderSchemaDrift) as raised:
        extract_concept_datapoints(payload, taxonomy="us-gaap", concept="Revenues")
    assert "SECRET-VALUE" not in str(raised.value)
    assert raised.value.problems == (
        ("facts.us-gaap.Revenues.units.USD.0.restatedBy", "extra_forbidden"),
    )


def test_a_drifted_concept_nobody_asked_for_still_raises() -> None:
    payload = _payload()
    payload["facts"]["us-gaap"]["Other"] = {"units": {"USD": [{"surprise": 1}]}}
    with pytest.raises(ProviderSchemaDrift):
        extract_concept_datapoints(payload, taxonomy="us-gaap", concept="Revenues")


@pytest.mark.parametrize(
    ("key", "bad"),
    [("val", "85000000000"), ("end", 20260630), ("accn", None), ("form", 10), ("fy", "2026")],
)
def test_a_mistyped_entry_field_raises(key: str, bad: object) -> None:
    payload = _payload()
    _entry(payload)[key] = bad
    with pytest.raises(ProviderSchemaDrift):
        parse_companyfacts(payload)


@pytest.mark.parametrize("key", ["end", "val", "accn", "form", "filed"])
def test_a_required_entry_field_that_is_missing_raises(key: str) -> None:
    payload = _payload()
    del _entry(payload)[key]
    with pytest.raises(ProviderSchemaDrift) as raised:
        parse_companyfacts(payload)
    assert any(kind == "missing" for _, kind in raised.value.problems)


def test_the_top_level_is_validated_too() -> None:
    payload = _payload()
    payload["unexpected"] = 1
    with pytest.raises(ProviderSchemaDrift):
        parse_companyfacts(payload)
    payload = _payload()
    del payload["entityName"]
    with pytest.raises(ProviderSchemaDrift):
        parse_companyfacts(payload)


def test_an_instant_fact_has_no_start_and_a_concept_may_have_no_label() -> None:
    payload = _payload()
    payload["facts"]["us-gaap"]["Revenues"].pop("label", None)
    _entry(payload).pop("start", None)
    (dp,) = extract_concept_datapoints(payload, taxonomy="us-gaap", concept="Revenues")
    assert dp.period_start is None


def test_a_floating_point_value_is_accepted() -> None:
    payload = _payload()
    _entry(payload)["val"] = 1.25
    (dp,) = extract_concept_datapoints(payload, taxonomy="us-gaap", concept="Revenues")
    assert dp.value == 1.25


def test_the_message_names_only_paths_and_kinds_and_caps_the_list() -> None:
    payload = _payload()
    payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"] = [
        {"end": 1, "val": "x", "accn": 2, "form": 3, "filed": 4, f"extra{i}": "v"} for i in range(4)
    ]
    with pytest.raises(ProviderSchemaDrift) as raised:
        parse_companyfacts(payload)
    message = str(raised.value)
    assert message.startswith("sec_edgar companyfacts does not match its model: ")
    assert "more)" in message  # more than five problems: the rest are counted, not listed


def test_every_unit_of_a_concept_is_extracted() -> None:
    payload = _payload()
    usd = _entry(payload)
    payload["facts"]["us-gaap"]["Revenues"]["units"]["EUR"] = [dict(usd, val=7)]
    datapoints = extract_concept_datapoints(payload, taxonomy="us-gaap", concept="Revenues")
    assert sorted((d.unit, d.value) for d in datapoints) == [("EUR", 7), ("USD", 85_000_000_000)]
