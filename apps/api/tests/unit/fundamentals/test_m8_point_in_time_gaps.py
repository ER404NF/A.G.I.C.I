"""M8 gate rows 12, 35 and 38: company-concept parsing, consolidation mismatch, a reported zero."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from trading_platform.fundamentals.normalization.derivations import FlowFact, derive_quarters
from trading_platform.fundamentals.normalization.periods import PeriodSemantics
from trading_platform.fundamentals.sources.sec.companyfacts import (
    CompanyFactsParseError,
    parse_companyconcept,
    parse_companyfacts,
)

CONCEPT = (
    b'{"cik": 320193, "taxonomy": "us-gaap", "tag": "Revenues", "label": "Revenues",'
    b' "units": {"USD": [{"start": "2025-01-01", "end": "2025-03-31", "val": 0,'
    b' "accn": "0000320193-25-000001", "filed": "2025-05-01", "form": "10-Q"}]}}'
)


def test_companyconcept_gives_the_same_facts_as_companyfacts() -> None:
    cik, facts = parse_companyconcept(CONCEPT)
    wrapped = (
        b'{"cik": 320193, "facts": {"us-gaap": {"Revenues": {"label": "Revenues", "units": '
        + CONCEPT.split(b'"units": ')[1][:-1]
        + b"}}}}"
    )
    assert (cik, [f.source_fact_id for f in facts]) == (
        parse_companyfacts(wrapped)[0],
        [f.source_fact_id for f in parse_companyfacts(wrapped)[1]],
    )


def test_a_reported_zero_is_kept_as_zero() -> None:  # row 38
    _, facts = parse_companyconcept(CONCEPT)
    assert facts[0].value_decimal == Decimal(0) and facts[0].value_decimal is not None


@pytest.mark.parametrize("payload", [b"{}", b'{"units": {}, "cik": 1}', b"[1]"])
def test_a_malformed_concept_payload_is_refused(payload: bytes) -> None:
    with pytest.raises(CompanyFactsParseError):
        parse_companyconcept(payload)


def _flow(semantics: PeriodSemantics, end: date, value: str) -> FlowFact:
    return FlowFact(
        metric="revenue",
        unit="TRY",
        period_start=date(2025, 1, 1),
        period_end=end,
        semantics=semantics,
        value=Decimal(value),
        source_fact_id=end.isoformat(),
        accession="a",
        knowledge_start=datetime(2025, 8, 1, tzinfo=UTC),
        consolidation_scope="CONSOLIDATED",
    )


def test_a_quarter_is_never_derived_across_consolidation_scopes() -> None:  # row 35
    q1 = _flow(PeriodSemantics.QUARTER_ONLY, date(2025, 3, 31), "100")
    half = _flow(PeriodSemantics.YTD_2Q, date(2025, 6, 30), "250")
    assert [d.value for d in derive_quarters([q1, half]).derived] == [Decimal("150")]

    mixed = derive_quarters([replace(q1, consolidation_scope="UNCONSOLIDATED"), half])
    assert mixed.derived == ()
    assert [m.flag for m in mixed.missing] == ["CONSOLIDATION_MISMATCH"]
