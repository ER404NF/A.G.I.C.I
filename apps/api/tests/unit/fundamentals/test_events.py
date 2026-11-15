"""SEC filing events (M8.32, M8.52, M8.53): the timeline entry a filing becomes."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from trading_platform.fundamentals.events import (
    EVENT_PARSER_VERSION,
    EVENT_TYPE_FILING,
    build_filing_event,
    event_id_for,
)
from trading_platform.fundamentals.models import RegulatoryFiling

ISSUER = uuid.UUID("11111111-1111-1111-1111-111111111111")
ACCEPTED = datetime(2026, 5, 5, 20, 0, tzinfo=UTC)
OBSERVED = datetime(2026, 5, 5, 20, 0, 30, tzinfo=UTC)


def filing(**over: object) -> RegulatoryFiling:
    values: dict[str, object] = {
        "filing_id": uuid.uuid4(),
        "issuer_id": ISSUER,
        "source": "SEC",
        "source_filing_id": "0000789019-26-000005",
        "form_type": "10-Q",
        "filed_date": date(2026, 5, 5),
        "accepted_at": ACCEPTED,
        "first_observed_at": OBSERVED,
        "report_period_start": date(2026, 1, 1),
        "report_period_end": date(2026, 3, 31),
        "primary_document": "q1.htm",
        "primary_document_url": "https://www.sec.gov/Archives/edgar/data/789019/000078901926000005/q1.htm",
        "items": None,
    }
    values.update(over)
    return RegulatoryFiling(**values)


def build(row: RegulatoryFiling) -> dict:  # type: ignore[type-arg]
    return build_filing_event(row, cik="0000789019", instrument_id=None)


def test_the_times_that_mean_different_things_stay_in_different_places() -> None:
    event = build(filing())
    assert event["occurred_at"] == ACCEPTED  # the announcement
    assert event["observed_at"] == OBSERVED  # when we first saw it
    assert event["effective_date"] == date(2026, 3, 31)  # what it is about
    payload = event["payload"]
    assert payload["filed_date"] == "2026-05-05"  # a date, kept apart from the acceptance moment
    assert payload["report_period_start"] == "2026-01-01"
    assert event["source"] == "SEC" and event["source_event_id"] == "0000789019-26-000005"
    assert event["event_type"] == EVENT_TYPE_FILING == "REGULATORY_FILING"
    assert event["parser_version"] == EVENT_PARSER_VERSION


def test_an_unknown_acceptance_time_is_not_replaced_by_the_filing_date() -> None:
    event = build(filing(accepted_at=None))
    assert event["occurred_at"] is None  # a date is not a moment: nothing is invented
    assert event["observed_at"] == OBSERVED
    assert event["payload"]["filed_date"] == "2026-05-05"


def test_the_title_names_the_form_and_an_eight_k_lists_its_item_numbers() -> None:
    plain = build(filing())
    assert plain["title"] == "10-Q filed" and plain["summary"] is None
    eight_k = build(filing(form_type="8-K", items="2.02,9.01", report_period_end=None))
    assert eight_k["title"] == "8-K filed" and eight_k["summary"] == "Items: 2.02,9.01"
    assert eight_k["payload"]["items"] == "2.02,9.01" and eight_k["effective_date"] is None
    assert build(filing(items="  "))["summary"] is None  # blank is no items


def test_an_amendment_is_flagged_and_out_of_scope_forms_are_kept_and_flagged() -> None:
    amended = build(filing(form_type="10-K/A"))["payload"]
    assert amended["is_amendment"] is True and amended["in_v1_scope"] is True
    other = build(filing(form_type="S-8"))
    assert other["payload"]["in_v1_scope"] is False and other["title"] == "S-8 filed"  # not dropped


def test_the_link_is_the_primary_document_or_else_the_filing_folder() -> None:
    assert build(filing())["source_url"].endswith("/q1.htm")
    bare = build(filing(primary_document=None, primary_document_url=None))
    assert bare["source_url"] == (
        "https://www.sec.gov/Archives/edgar/data/789019/000078901926000005/"
    )  # never empty: the column is NOT NULL, and the folder always exists


def test_the_event_id_is_stable_for_the_same_filing_and_differs_between_filings() -> None:
    assert event_id_for("SEC", "0000789019-26-000005") == event_id_for(
        "SEC", "0000789019-26-000005"
    )
    assert event_id_for("SEC", "0000789019-26-000005") != event_id_for(
        "SEC", "0000789019-26-000004"
    )
    assert event_id_for("SEC", "x") != event_id_for(
        "KAP", "x"
    )  # the source is part of the identity
    assert build(filing())["event_id"] == event_id_for("SEC", "0000789019-26-000005")


def test_the_instrument_is_whatever_the_caller_resolved() -> None:
    instrument = uuid.uuid4()
    event = build_filing_event(filing(), cik="0000789019", instrument_id=instrument)
    assert event["instrument_id"] == instrument and build(filing())["instrument_id"] is None
