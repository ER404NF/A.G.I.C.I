"""How one M8 value or filing becomes tool output, without a database (M10.12, M10.29)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from trading_platform.assistant.tools.fundamentals_tools import (
    MAX_TEXT,
    _coded,
    _derived,
    _filing,
    _point,
)
from trading_platform.fundamentals.domain.filings import V1_FORMS
from trading_platform.fundamentals.models import NormalizedFinancialFactRow, RegulatoryFiling
from trading_platform.fundamentals.normalization.metrics import DerivedStatus, DerivedValue, Reason
from trading_platform.fundamentals.queries import MetricPoint, TtmWindow

KNOWN = datetime(2026, 5, 5, 20, 0, 30, tzinfo=UTC)
FILING_ID = uuid.uuid4()
FACT_ID = uuid.uuid4()


def fact(**over: Any) -> NormalizedFinancialFactRow:
    fields: dict[str, Any] = {
        "normalized_fact_id": FACT_ID,
        "canonical_metric": "revenue",
        "value": Decimal("1234.50"),
        "unit": "EUR",
        "value_origin": "REPORTED",
        "period_start": date(2026, 1, 1),
        "period_end": date(2026, 3, 31),
        "instant_date": None,
        "period_semantics": "QUARTER_ONLY",
        "flags": ["RESTATED"],
        "formula": None,
        "knowledge_start": KNOWN,
    }
    return NormalizedFinancialFactRow(**{**fields, **over})


def filing(**over: Any) -> RegulatoryFiling:
    fields: dict[str, Any] = {
        "filing_id": FILING_ID,
        "source": "SEC",
        "source_filing_id": "0000320193-26-000010",
        "form_type": "10-Q",
        "primary_document_url": "https://www.sec.gov/Archives/x.htm",
        "accepted_at": datetime(2026, 5, 5, 20, 0, tzinfo=UTC),
        "first_observed_at": datetime(2026, 7, 1, 8, 0, tzinfo=UTC),
        "filed_date": date(2026, 5, 5),
        "report_period_start": date(2026, 1, 1),
        "report_period_end": date(2026, 3, 31),
        "fiscal_year": 2026,
        "fiscal_period": "Q1",
        "items": None,
        "amendment_of": None,
    }
    return RegulatoryFiling(**{**fields, **over})


def point(**over: Any) -> MetricPoint:
    fields: dict[str, Any] = {
        "fact": fact(),
        "filing": filing(),
        "knowledge_end": None,
        "confirmed_by": ("0000320193-27-000005", "0000320193-27-000009"),
        "concept": "us-gaap:Revenues",
    }
    return MetricPoint(**{**fields, **over})


# ---- one reported value -------------------------------------------------------------------------


def test_a_reported_value_carries_everything_m8_knows_about_it() -> None:
    shown = _point(point())
    assert shown == {
        "fact_id": str(FACT_ID),
        "value": "1234.50",
        "unit": "EUR",
        "origin": "REPORTED",
        "status": "NORMALIZED",
        "period_start": "2026-01-01",
        "period_end": "2026-03-31",
        "instant_date": None,
        "period_semantics": "QUARTER_ONLY",
        "flags": ["RESTATED"],
        "formula": None,
        "knowledge_start": "2026-05-05T20:00:30Z",
        "confirmed_by": ["0000320193-27-000005", "0000320193-27-000009"],
        "source": {
            "filing_id": str(FILING_ID),
            "regulator": "SEC",
            "accession": "0000320193-26-000010",
            "form": "10-Q",
            "concept": "us-gaap:Revenues",
        },
        "untrusted": {},
    }


def test_the_value_is_the_filing_s_own_knowledge_time_not_the_filing_row_s() -> None:
    # the fact became knowable when its filing did; the row for the filing may say otherwise later
    shown = _point(point(fact=fact(knowledge_start=datetime(2026, 5, 6, tzinfo=UTC))))
    assert shown["knowledge_start"] == "2026-05-06T00:00:00Z"


def test_a_derived_value_is_marked_and_keeps_its_formula() -> None:
    shown = _point(
        point(fact=fact(value_origin="DERIVED", formula="YTD_2Q - Q1", flags=["DERIVED_QUARTER"]))
    )
    assert shown["status"] == "DERIVED" and shown["origin"] == "DERIVED"
    assert shown["formula"] == "YTD_2Q - Q1" and shown["flags"] == ["DERIVED_QUARTER"]


def test_a_balance_has_a_date_and_no_period() -> None:
    shown = _point(
        point(
            fact=fact(
                period_start=None,
                period_end=None,
                instant_date=date(2026, 6, 30),
                period_semantics="INSTANT",
            )
        )
    )
    assert (shown["period_start"], shown["period_end"], shown["instant_date"]) == (
        None,
        None,
        "2026-06-30",
    )


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Decimal("1E+3"), "1000"),
        (Decimal("95"), "95"),
        (Decimal("0.000001"), "0.000001"),
        (Decimal("-12.340"), "-12.340"),
        (Decimal("1.2E-7"), "0.00000012"),
    ],
)
def test_a_value_is_always_plain_decimal_text_never_an_exponent(value: Decimal, text: str) -> None:
    assert _point(point(fact=fact(value=value)))["value"] == text


def test_a_fact_without_a_value_is_a_bug_not_an_empty_figure() -> None:
    with pytest.raises(ValueError, match="has no value"):
        _point(point(fact=fact(value=None)))


def test_a_concept_with_no_source_fact_is_null() -> None:
    assert _point(point(concept=None))["source"]["concept"] is None


# ---- one trailing window ------------------------------------------------------------------------


def window(**over: Any) -> TtmWindow:
    result: dict[str, Any] = {
        "metric": "ttm_revenue",
        "status": DerivedStatus.COMPUTED,
        "value": Decimal("1E+3"),
        "unit": "USD",
        "reason": None,
        "formula": "Q0 + Q-1 + Q-2 + Q-3",
        "formula_version": "derived-v1",
        "input_fact_ids": ("a", "b", "c", "d"),
        "calculated_at": datetime(2027, 1, 1, tzinfo=UTC),
        "knowledge_start": KNOWN,
        "period_start": date(2025, 4, 1),
        "period_end": date(2026, 3, 31),
        "flags": ("MIXED",),
    }
    return TtmWindow(date(2026, 3, 31), DerivedValue(**{**result, **over}))


def test_a_computed_window_has_its_value_unit_period_formula_and_inputs() -> None:
    assert _derived(window()) == {
        "metric": "ttm_revenue",
        "status": "COMPUTED",
        "value": "1000",
        "unit": "USD",
        "reason": None,
        "quarter_end": "2026-03-31",
        "period_start": "2025-04-01",
        "period_end": "2026-03-31",
        "flags": ["MIXED"],
        "formula": "Q0 + Q-1 + Q-2 + Q-3",
        "formula_version": "derived-v1",
        "input_fact_ids": ["a", "b", "c", "d"],
        "knowledge_start": "2026-05-05T20:00:30Z",
    }


def test_a_withheld_window_says_why_and_has_no_number() -> None:
    shown = _derived(
        window(
            status=DerivedStatus.UNAVAILABLE,
            value=None,
            unit=None,
            reason=Reason.CURRENCY_MISMATCH,
            period_start=None,
            period_end=None,
            flags=(),
            knowledge_start=None,
        )
    )
    assert shown["status"] == "UNAVAILABLE" and shown["reason"] == "CURRENCY_MISMATCH"
    assert shown["value"] is None and shown["unit"] is None
    assert (shown["period_start"], shown["period_end"], shown["knowledge_start"]) == (
        None,
        None,
        None,
    )
    assert shown["quarter_end"] == "2026-03-31" and shown["flags"] == []


def test_a_window_with_no_quarter_end_has_none() -> None:
    assert _derived(TtmWindow(None, window().result))["quarter_end"] is None


# ---- codes and outside text ---------------------------------------------------------------------


def test_a_code_is_shown_plainly_and_anything_else_is_fenced() -> None:
    plain, fenced = _coded({"a": "10-K/A", "b": None, "c": "us-gaap:Revenues", "d": "two words"})
    assert plain == {"a": "10-K/A", "b": None, "c": "us-gaap:Revenues", "d": None}
    assert set(fenced) == {"d"} and fenced["d"]["text"] == "two words"


def test_fenced_text_is_cut_to_its_limit_and_says_so() -> None:
    long = "x " * (MAX_TEXT + 50)
    _, fenced = _coded({"v": long})
    assert fenced["v"]["truncated"] is True and len(fenced["v"]["text"]) <= MAX_TEXT


# ---- one filing ---------------------------------------------------------------------------------


def test_a_filing_is_its_identity_dates_and_whether_it_amends() -> None:
    row = filing()
    amended = uuid.uuid4()
    shown = _filing(filing(form_type="10-K/A", amendment_of=amended, items="2.02,9.01"))
    assert shown["is_amendment"] is True and shown["amendment_of"] == str(amended)
    assert shown["form_type"] == "10-K/A" and shown["untrusted"]["items"]["text"] == "2.02,9.01"
    plain = _filing(row)
    assert plain["is_amendment"] is False and plain["amendment_of"] is None
    assert plain["filing_id"] == str(FILING_ID) and plain["fiscal_year"] == 2026
    assert plain["fiscal_period"] == "Q1" and plain["source"] == "SEC"
    assert plain["filed_date"] == "2026-05-05"
    assert (plain["report_period_start"], plain["report_period_end"]) == (
        "2026-01-01",
        "2026-03-31",
    )
    assert plain["accepted_at"] == "2026-05-05T20:00:00Z"
    assert plain["knowledge_start"] == "2026-07-01T08:00:00Z"  # first seen long after acceptance
    assert plain["untrusted"]["items"] is None
    assert plain["untrusted"]["url"]["text"] == "https://www.sec.gov/Archives/x.htm"


def test_a_filing_is_known_from_the_later_of_its_acceptance_and_first_sight() -> None:
    early_sight = filing(
        accepted_at=datetime(2026, 7, 1, 8, 0, tzinfo=UTC),
        first_observed_at=datetime(2026, 5, 5, 20, 0, tzinfo=UTC),
    )
    assert _filing(early_sight)["knowledge_start"] == "2026-07-01T08:00:00Z"
    unaccepted = filing(accepted_at=None, first_observed_at=datetime(2026, 5, 6, tzinfo=UTC))
    assert _filing(unaccepted)["knowledge_start"] == "2026-05-06T00:00:00Z"
    assert _filing(unaccepted)["accepted_at"] is None


def test_a_form_outside_the_v1_scope_says_so() -> None:
    inside = sorted(V1_FORMS)[0]
    assert _filing(filing(form_type=inside))["in_v1_scope"] is True
    assert "S-1" not in V1_FORMS
    assert _filing(filing(form_type="S-1"))["in_v1_scope"] is False
