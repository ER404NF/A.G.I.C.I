"""ISO 10383 MIC parsing and venue planning (M3 tests 001-002). Fixtures are synthetic."""

from __future__ import annotations

import pytest

from trading_platform.instruments.parsers.common import NotADataFileError, SchemaMismatchError
from trading_platform.instruments.parsers.iso_mic import parse_iso_mic
from trading_platform.instruments.venue_registry import (
    WARNING_EXPIRED_IN_USE,
    VenueRow,
    plan_venue_registry,
)

HEADER = (
    "COUNTRY,ISO COUNTRY CODE (ISO 3166),MIC,OPERATING MIC,OPRT/SGMT,"
    "MARKET NAME-INSTITUTION DESCRIPTION,LEGAL ENTITY NAME,LEI,MARKET CATEGORY CODE,"
    "ACRONYM,CITY,WEBSITE,STATUS"
)


def _csv(*rows: str, header: str = HEADER) -> bytes:
    return ("\n".join([header, *rows]) + "\n").encode()


XNAS = (
    "UNITED STATES,US,XNAS,XNAS,OPRT,NASDAQ STOCK MARKET,NASDAQ INC,LEI1,NSPD,"
    "NASDAQ,NEW YORK,WWW.NASDAQ.COM,ACTIVE"
)
XIST = "TURKEY,TR,XIST,XIST,OPRT,BORSA ISTANBUL,BORSA ISTANBUL AS,,NSPD,BIST,ISTANBUL,,ACTIVE"
OLD = "UNITED STATES,US,XOLD,XOLD,OPRT,OLD MARKET,,,,,,,EXPIRED"


def test_parses_a_registry_fixture_including_optional_columns() -> None:
    result = parse_iso_mic(_csv(XNAS, XIST))
    assert [r.mic for r in result.records] == ["XNAS", "XIST"]
    xnas = result.records[0]
    assert (xnas.operating_mic, xnas.mic_type, xnas.country_code) == ("XNAS", "OPRT", "US")
    assert xnas.lei == "LEI1" and xnas.city == "NEW YORK"
    assert result.records[1].lei is None  # blank optional cell


def test_column_order_and_case_do_not_matter_and_extras_are_ignored() -> None:
    header = (
        "status,mic,operating mic,oprt/sgmt,market name-institution description,"
        "iso country code (iso 3166),extra"
    )
    result = parse_iso_mic(_csv("ACTIVE,XNYS,XNYS,OPRT,NYSE,US,ignored", header=header))
    assert [r.mic for r in result.records] == ["XNYS"]


def test_a_wrong_header_is_a_schema_mismatch() -> None:
    with pytest.raises(SchemaMismatchError, match="OPERATING MIC"):
        parse_iso_mic(_csv("x", header="MIC,NAME,STATUS"))


def test_html_and_empty_bodies_are_not_data() -> None:
    for body in (b"<html><body>blocked</body></html>", b"   \n"):
        with pytest.raises(NotADataFileError):
            parse_iso_mic(body)


def test_bad_rows_are_skipped_and_counted_never_guessed() -> None:
    result = parse_iso_mic(
        _csv(
            XNAS,
            "US,US,BAD!,XNAS,OPRT,NAME,,,,,,,ACTIVE",  # invalid MIC
            XNAS,  # duplicate MIC
            "US,US,XSEG,XNAS,MAYBE,NAME,,,,,,,ACTIVE",  # bad OPRT/SGMT
            "US,USA,XLON,XLON,OPRT,LSE,,,,,,,ACTIVE",  # bad country
            "US,US,XZZZ,XZZZ,OPRT,X,,,,,,,PENDING",  # unknown status
            XIST,
        )
    )
    assert [r.mic for r in result.records] == ["XNAS", "XIST"]
    assert result.total_rows == 7 and result.unparsable == 5


def _row(mic: str = "XNAS", name: str = "NASDAQ", life: str = "ACTIVE", **kw: object) -> VenueRow:
    base: dict[str, object] = {
        "mic": mic,
        "operating_mic": mic,
        "mic_type": "OPRT",
        "name": name,
        "legal_entity_name": None,
        "lei": None,
        "market_category": None,
        "acronym": None,
        "country_code": "US",
        "city": None,
        "website": None,
        "lifecycle_status": life,
    }
    base.update(kw)
    return VenueRow(**base)  # type: ignore[arg-type]


def test_planner_creates_updates_and_is_idempotent() -> None:
    existing = {"XNAS": _row(name="Placeholder")}
    plan = plan_venue_registry([_row(), _row("XIST", "BORSA")], existing)
    assert [r.mic for r in plan.created] == ["XIST"]
    assert [r.mic for r in plan.updated] == ["XNAS"]
    again = plan_venue_registry([_row()], {"XNAS": _row()})
    assert again.unchanged == 1 and not again.created and not again.updated


def test_expired_mic_is_not_created_but_deactivates_an_existing_one() -> None:
    assert plan_venue_registry([_row("XOLD", life="INACTIVE")], {}).skipped_expired == 1
    plan = plan_venue_registry([_row(life="INACTIVE")], {"XNAS": _row()}, in_use={"XNAS": 3})
    assert [r.lifecycle_status for r in plan.updated] == ["INACTIVE"]
    assert [w.code for w in plan.warnings] == [WARNING_EXPIRED_IN_USE]
