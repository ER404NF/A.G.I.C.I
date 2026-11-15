"""The normalization review queue (M8.78): what the normalizer could not or would not decide.

A read-only view over one normalization pass. It groups what was left out or flagged, so a person
(or a test) can decide whether a mapping should change. Nothing here approves, rejects or changes a
mapping: a mapping changes by editing ``mappings.py`` and bumping the version (ADR-0024).

What is listed, per M8.78:

* NEW_CUSTOM_CONCEPT      an issuer-defined tag; never matched to a standard metric on its own
* UNMAPPED_CONCEPT        a standard concept with no mapping rule
* AMBIGUOUS_CANDIDATE     different values for one metric and period in one filing: nothing picked
* UNIT_MISMATCH           a mapped concept reported in a unit the metric does not expect
* PERIOD_ANOMALY          a period type that does not fit the metric, or an unusual duration

Not listed: segment (dimensioned) facts, which are excluded by design and would drown everything
else; reconciliation failures (the check is not run by the normalizer) and "major mapping behaviour
change" (there is no comparison between mapping versions yet).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.normalization.engine import NormalizationReport
from trading_platform.fundamentals.normalization.mappings import NormalizationStatus

MAX_EXAMPLES = 3


class ReviewKind(StrEnum):
    NEW_CUSTOM_CONCEPT = "NEW_CUSTOM_CONCEPT"
    UNMAPPED_CONCEPT = "UNMAPPED_CONCEPT"
    AMBIGUOUS_CANDIDATE = "AMBIGUOUS_CANDIDATE"
    UNIT_MISMATCH = "UNIT_MISMATCH"
    PERIOD_ANOMALY = "PERIOD_ANOMALY"


_BY_STATUS = {
    NormalizationStatus.CUSTOM_TAG_REVIEW: ReviewKind.NEW_CUSTOM_CONCEPT,
    NormalizationStatus.UNMAPPED: ReviewKind.UNMAPPED_CONCEPT,
    NormalizationStatus.UNIT_MISMATCH: ReviewKind.UNIT_MISMATCH,
    NormalizationStatus.PERIOD_MISMATCH: ReviewKind.PERIOD_ANOMALY,
}


@dataclass(frozen=True)
class ReviewItem:
    kind: ReviewKind
    subject: str  # "taxonomy:concept" for a concept, the canonical metric for a metric-level issue
    count: int
    unit: str | None
    label: str | None  # the filer's own label for the concept, when there is one
    examples: tuple[str, ...]  # a few "accession period" strings to look at first


def _period(start: object, end: object, instant: object) -> str:
    return f"{instant}" if instant else f"{start}..{end}"


def build_review(
    raw_facts: Sequence[RawFinancialFact], report: NormalizationReport
) -> list[ReviewItem]:
    """Group the pass's exclusions and flags, biggest first within each kind."""

    by_id = {str(f.source_fact_id): f for f in raw_facts}
    buckets: dict[tuple[ReviewKind, str, str | None], list[tuple[str, str | None]]] = defaultdict(
        list
    )

    for excluded in report.excluded:
        kind = _BY_STATUS.get(excluded.status)
        fact = by_id.get(excluded.source_fact_id)
        if kind is None or fact is None:
            continue  # dimensioned and invalid facts are not review items
        example = f"{fact.accession} {_period(fact.start_date, fact.end_date, fact.instant_date)}"
        buckets[(kind, f"{fact.taxonomy}:{fact.concept}", fact.unit)].append((example, fact.label))

    for normalized in report.facts:
        example = (
            f"{normalized.accession} "
            f"{_period(normalized.period_start, normalized.period_end, normalized.instant_date)}"
        )
        if normalized.status is NormalizationStatus.AMBIGUOUS:
            buckets[
                (ReviewKind.AMBIGUOUS_CANDIDATE, normalized.canonical_metric, normalized.unit)
            ].append((example, None))
        if "UNUSUAL_DURATION" in normalized.flags:
            buckets[
                (ReviewKind.PERIOD_ANOMALY, normalized.canonical_metric, normalized.unit)
            ].append((example, None))

    items = [
        ReviewItem(
            kind=kind,
            subject=subject,
            count=len(members),
            unit=unit,
            label=next((label for _, label in members if label), None),
            examples=tuple(dict.fromkeys(example for example, _ in members))[:MAX_EXAMPLES],
        )
        for (kind, subject, unit), members in buckets.items()
    ]
    order = list(ReviewKind)
    return sorted(items, key=lambda i: (order.index(i.kind), -i.count, i.subject))
