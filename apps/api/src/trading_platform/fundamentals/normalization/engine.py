"""The normalization engine (M8.22-M8.31, M8.57-M8.58, M8.70): raw facts to canonical facts.

Pure: raw facts and the filings' knowledge times in, normalized facts and an account of everything
that was NOT normalized out. Each filing is its own target: facts are resolved within one accession,
so the same restated comparative in a later filing becomes a separate normalized fact and the
point-in-time layer, not this one, decides which version is current.

A fact whose filing's knowledge time is unknown is NOT normalized: without it there is no honest
``knowledge_start``, and assuming availability is precisely the lookahead this design forbids.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.normalization.derivations import (
    DerivedQuarter,
    FlowFact,
    MissingPrior,
    derive_quarters,
)
from trading_platform.fundamentals.normalization.duplicates import Candidate, resolve
from trading_platform.fundamentals.normalization.mappings import (
    MAPPING_VERSION,
    NormalizationStatus,
    assess,
)
from trading_platform.fundamentals.normalization.periods import PeriodSemantics, classify_period

PARSER_VERSION = "m8-normalizer-1"
_NAMESPACE = uuid.UUID("c3b8d2f4-59a1-4e07-8f3d-2a6e7b9c1d05")


@dataclass(frozen=True)
class NormalizedFact:
    normalized_fact_id: uuid.UUID
    issuer_id: str
    accession: str
    canonical_metric: str
    unit: str
    value: Decimal | None  # None when AMBIGUOUS: no value is picked
    period_start: date | None
    period_end: date | None
    instant_date: date | None
    semantics: PeriodSemantics
    # The filing's own fiscal labels (from the source), NOT this fact's period: comparative facts
    # in a filing carry the filing's labels (M8.21-M8.22).
    filing_fiscal_year: int | None
    filing_fiscal_period: str | None
    value_origin: str  # REPORTED | DERIVED
    status: NormalizationStatus
    flags: tuple[str, ...]
    mapping_version: str
    knowledge_start: datetime
    source_fact_ids: tuple[str, ...]  # the fact(s) this came from; two for a derivation
    formula: str | None = None


@dataclass(frozen=True)
class Excluded:
    source_fact_id: str
    status: NormalizationStatus
    flags: tuple[str, ...]


@dataclass
class NormalizationReport:
    facts: list[NormalizedFact] = field(default_factory=list)
    excluded: list[Excluded] = field(default_factory=list)
    unanchored: list[str] = field(default_factory=list)  # facts whose filing time is unknown
    missing_prior: list[MissingPrior] = field(default_factory=list)

    def status_counts(self) -> Counter[str]:
        counts: Counter[str] = Counter(f.status.value for f in self.facts)
        counts.update(e.status.value for e in self.excluded)
        return counts


def _id(*parts: object) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, "|".join(str(p) for p in parts))


def normalize(
    issuer_id: str,
    raw_facts: list[RawFinancialFact],
    knowledge_by_accession: dict[str, datetime],
    *,
    amended_accessions: frozenset[str] = frozenset(),
) -> NormalizationReport:
    report = NormalizationReport()
    groups: dict[tuple[str, str, str, date | None, date | None, date | None], list[Candidate]] = (
        defaultdict(list)
    )

    for fact in raw_facts:
        if fact.accession not in knowledge_by_accession:
            report.unanchored.append(str(fact.source_fact_id))
            continue
        assessment = assess(fact)
        if assessment.rule is None or assessment.status is not NormalizationStatus.NORMALIZED:
            report.excluded.append(
                Excluded(str(fact.source_fact_id), assessment.status, assessment.flags)
            )
            continue
        key = (
            fact.accession,
            assessment.rule.canonical_metric,
            fact.unit,
            fact.start_date,
            fact.end_date,
            fact.instant_date,
        )
        groups[key].append(Candidate(fact, assessment.rule))

    for key, candidates in sorted(groups.items(), key=lambda item: str(item[0])):
        accession, metric, unit, start, end, instant = key
        resolution = resolve(candidates, target_accession=accession)
        classification = classify_period(start, end, instant, candidates[0].fact.fiscal_period)
        flags: list[str] = []
        if classification.unusual_duration:
            flags.append("UNUSUAL_DURATION")
        if accession in amended_accessions:
            flags.append("AMENDED_FILING")
        if len(candidates) > 1:
            flags.append("DUPLICATE_CONTEXT")
        anchor = knowledge_by_accession[accession]
        if resolution.chosen is None:
            first = resolution.competing[0].fact
            report.facts.append(
                NormalizedFact(
                    normalized_fact_id=_id(
                        accession, metric, unit, start, end, instant, MAPPING_VERSION, "AMB"
                    ),
                    issuer_id=issuer_id,
                    accession=accession,
                    canonical_metric=metric,
                    unit=unit,
                    value=None,
                    period_start=start,
                    period_end=end,
                    instant_date=instant,
                    semantics=classification.semantics,
                    filing_fiscal_year=first.fiscal_year,
                    filing_fiscal_period=first.fiscal_period,
                    value_origin="REPORTED",
                    status=NormalizationStatus.AMBIGUOUS,
                    flags=tuple(flags),
                    mapping_version=MAPPING_VERSION,
                    knowledge_start=anchor,
                    source_fact_ids=tuple(str(c.fact.source_fact_id) for c in resolution.competing),
                )
            )
            continue
        chosen = resolution.chosen
        raw_value = chosen.fact.value_decimal
        if raw_value is None:  # assess() rejects non-numeric facts; fail loudly if that changes
            raise ValueError("a normalized fact must be numeric")
        report.facts.append(
            NormalizedFact(
                normalized_fact_id=_id(chosen.fact.source_fact_id, metric, MAPPING_VERSION),
                issuer_id=issuer_id,
                accession=accession,
                canonical_metric=metric,
                unit=unit,
                value=raw_value * chosen.rule.sign_multiplier,
                period_start=start,
                period_end=end,
                instant_date=instant,
                semantics=classification.semantics,
                filing_fiscal_year=chosen.fact.fiscal_year,
                filing_fiscal_period=chosen.fact.fiscal_period,
                value_origin="REPORTED",
                status=NormalizationStatus.NORMALIZED,
                flags=tuple(flags),
                mapping_version=MAPPING_VERSION,
                knowledge_start=anchor,
                source_fact_ids=(str(chosen.fact.source_fact_id),),
            )
        )

    _add_derivations(issuer_id, report)
    return report


def _add_derivations(issuer_id: str, report: NormalizationReport) -> None:
    flows = [
        FlowFact(
            metric=f.canonical_metric,
            unit=f.unit,
            period_start=f.period_start,
            period_end=f.period_end,
            semantics=f.semantics,
            value=f.value,
            source_fact_id=f.source_fact_ids[0],
            accession=f.accession,
            knowledge_start=f.knowledge_start,
        )
        for f in report.facts
        if f.value is not None
        and f.period_start is not None
        and f.period_end is not None
        and f.status is NormalizationStatus.NORMALIZED
    ]
    result = derive_quarters(flows)
    report.missing_prior.extend(result.missing)
    for quarter in result.derived:
        report.facts.append(_derived_fact(issuer_id, quarter))


def _derived_fact(issuer_id: str, quarter: DerivedQuarter) -> NormalizedFact:
    return NormalizedFact(
        normalized_fact_id=_id(
            quarter.minuend.source_fact_id,
            quarter.subtrahend.source_fact_id,
            quarter.metric,
            MAPPING_VERSION,
            "DERIVED",
        ),
        issuer_id=issuer_id,
        accession=quarter.minuend.accession,
        canonical_metric=quarter.metric,
        unit=quarter.unit,
        value=quarter.value,
        period_start=quarter.period_start,
        period_end=quarter.period_end,
        instant_date=None,
        semantics=PeriodSemantics.QUARTER_ONLY,
        filing_fiscal_year=None,
        filing_fiscal_period=None,
        value_origin="DERIVED",
        status=NormalizationStatus.DERIVED,
        flags=("DERIVED_QUARTER",),
        mapping_version=MAPPING_VERSION,
        knowledge_start=quarter.knowledge_start,
        source_fact_ids=(quarter.minuend.source_fact_id, quarter.subtrahend.source_fact_id),
        formula=quarter.formula,
    )
