"""Deterministic duplicate resolution (M8.28).

Several facts can compete for the same metric, period and unit: the same number repeated by
different filings, an alternate concept for the same metric, a comparative restated in a later
filing. Ranking (best first): from the target filing, then the mapping priority. Facts of equal rank
that carry the SAME value are one fact seen twice (the lowest id is kept, the rest are recorded as
duplicates). Facts of equal rank with DIFFERENT values are ambiguous: the result is AMBIGUOUS and no
value is picked, because silently choosing the largest or the latest is exactly the error M8.28
forbids.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.normalization.mappings import MappingRule, NormalizationStatus


@dataclass(frozen=True)
class Candidate:
    fact: RawFinancialFact
    rule: MappingRule


@dataclass(frozen=True)
class Resolution:
    status: NormalizationStatus  # NORMALIZED or AMBIGUOUS
    chosen: Candidate | None
    duplicates: tuple[Candidate, ...]  # same value, same rank: recorded, not chosen
    competing: tuple[Candidate, ...]  # populated only when ambiguous
    reason: str


def _rank(candidate: Candidate, target_accession: str | None) -> tuple[int, int]:
    from_target = (
        0 if target_accession is not None and (candidate.fact.accession == target_accession) else 1
    )
    return (from_target, candidate.rule.priority)


def _value(candidate: Candidate) -> Decimal:
    value = candidate.fact.value_decimal
    if value is None:  # excluded upstream; guard so a bad caller fails loudly
        raise ValueError("a candidate fact must be numeric")
    return value


def resolve(candidates: list[Candidate], *, target_accession: str | None = None) -> Resolution:
    if not candidates:
        raise ValueError("there is nothing to resolve")
    best_rank = min(_rank(c, target_accession) for c in candidates)
    top = [c for c in candidates if _rank(c, target_accession) == best_rank]

    by_value: dict[Decimal, list[Candidate]] = {}
    for candidate in top:
        by_value.setdefault(_value(candidate), []).append(candidate)

    if len(by_value) > 1:
        ordered = sorted(top, key=lambda c: str(c.fact.source_fact_id))
        return Resolution(
            NormalizationStatus.AMBIGUOUS,
            None,
            (),
            tuple(ordered),
            f"{len(by_value)} different values share the top rank",
        )
    same = sorted(top, key=lambda c: str(c.fact.source_fact_id))
    return Resolution(
        NormalizationStatus.NORMALIZED,
        same[0],
        tuple(same[1:]),
        (),
        "from the target filing" if best_rank[0] == 0 else "by mapping priority",
    )
