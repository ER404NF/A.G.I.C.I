"""The raw XBRL fact (M8.16-M8.20). No normalization happens here.

Values are ``Decimal``: a filing fact is never a binary float (M8.17). ``decimals`` is kept as
reported and is NOT a scale factor (M8.18). The unit is part of the fact's identity (M8.19). The
period is an INSTANT or a DURATION; a duration is never assigned to a quarter from its end date
alone (M8.20), so this record keeps start and end exactly as filed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

# The taxonomies the regulator publishes. Anything else is a company extension (M8.26).
STANDARD_TAXONOMIES = frozenset({"us-gaap", "ifrs-full", "dei", "srt", "invest"})

_FACT_NAMESPACE = uuid.UUID("6b1d7a3e-2f0c-4d5e-9a41-8c0c9f0d4a11")


class PeriodType(StrEnum):
    INSTANT = "INSTANT"  # a balance-sheet point
    DURATION = "DURATION"  # an income / cash-flow interval


@dataclass(frozen=True)
class RawFinancialFact:
    source_fact_id: uuid.UUID
    cik: str
    accession: str  # the filing that reported it, dashed
    taxonomy: str
    concept: str
    label: str | None
    value_decimal: Decimal | None
    value_text: str | None
    unit: str
    start_date: date | None
    end_date: date | None
    instant_date: date | None
    dimensions: dict[str, str] = field(default_factory=dict)  # empty for company-facts input
    decimals: int | None = None  # as reported; None when the source does not carry it
    context_id: str | None = None
    is_custom_concept: bool = False
    source_locator: str | None = None
    form: str | None = None
    filed_date: date | None = None
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    frame: str | None = None
    taxonomy_version: str | None = None  # from an instance namespace; company facts carry none

    @property
    def period_type(self) -> PeriodType:
        return PeriodType.INSTANT if self.instant_date is not None else PeriodType.DURATION


def is_custom_taxonomy(taxonomy: str) -> bool:
    return taxonomy not in STANDARD_TAXONOMIES


def fact_identity(
    *,
    cik: str,
    accession: str,
    taxonomy: str,
    concept: str,
    unit: str,
    start: str | None,
    end: str | None,
    value: str,
    ordinal: int = 0,
) -> uuid.UUID:
    """A deterministic id for a fact as one filing reported it, so re-ingesting the same payload
    yields the same ids (idempotent). ``ordinal`` separates genuinely identical repeats."""

    parts = [cik, accession, taxonomy, concept, unit, start or "", end or "", value, str(ordinal)]
    return uuid.uuid5(_FACT_NAMESPACE, "|".join(parts))
