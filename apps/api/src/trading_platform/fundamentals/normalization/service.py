"""Run the normalizer for one issuer against the database (M8.70, M8.29-M8.31).

Reads raw facts and filings, normalizes, stores the new normalized facts (immutable: an existing
row is never rewritten), then recomputes point-in-time supersession across filings: where a later
filing changed a value, the earlier version's rows get ``knowledge_end`` and status SUPERSEDED. A
filing that merely repeated a value confirms it and supersedes nothing. Re-running is safe; the
supersession pass is recomputed from scratch each time so it cannot drift.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.domain.filings import is_amendment_form
from trading_platform.fundamentals.models import (
    NormalizationRunRow,
    NormalizedFinancialFactRow,
    RawFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.normalization.engine import (
    PARSER_VERSION,
    NormalizationReport,
    NormalizedFact,
    normalize,
)
from trading_platform.fundamentals.normalization.mappings import (
    MAPPING_VERSION,
    NormalizationStatus,
)
from trading_platform.fundamentals.normalization.pointintime import (
    FactKey,
    KnownFact,
    QueryMode,
    build_versions,
    knowledge_start,
    select_version,
)
from trading_platform.fundamentals.normalization.review import ReviewItem, build_review
from trading_platform.fundamentals.versions import current_mapping_version
from trading_platform.instruments.enums import IssuerIdentifierType
from trading_platform.instruments.models import IssuerIdentifier

BATCH = 400


@dataclass(frozen=True)
class NormalizationRunResult:
    run_id: uuid.UUID
    facts_inserted: int
    facts_total: int
    superseded: int
    excluded: dict[str, int]
    unanchored: int
    missing_prior: int


def _raw_from_row(row: RawFinancialFactRow, cik: str) -> RawFinancialFact:
    return RawFinancialFact(
        source_fact_id=row.source_fact_id,
        cik=cik,
        accession=row.accession,
        taxonomy=row.taxonomy,
        concept=row.concept,
        label=row.label,
        value_decimal=row.value_decimal,
        value_text=row.value_text,
        unit=row.unit,
        start_date=row.start_date,
        end_date=row.end_date,
        instant_date=row.instant_date,
        dimensions=dict(row.dimensions),
        decimals=row.decimals,
        context_id=row.context_id,
        is_custom_concept=row.is_custom_concept,
        source_locator=row.source_locator,
        form=row.form,
        filed_date=row.filed_date,
        fiscal_year=row.fiscal_year,
        fiscal_period=row.fiscal_period,
        frame=row.frame,
    )


def _row_values(fact: NormalizedFact, issuer_id: uuid.UUID, filing_id: uuid.UUID) -> dict[str, Any]:
    return {
        "normalized_fact_id": fact.normalized_fact_id,
        "issuer_id": issuer_id,
        "filing_id": filing_id,
        "canonical_metric": fact.canonical_metric,
        "value": fact.value,
        "unit": fact.unit,
        "period_start": fact.period_start,
        "period_end": fact.period_end,
        "instant_date": fact.instant_date,
        "period_semantics": fact.semantics.value,
        "filing_fiscal_year": fact.filing_fiscal_year,
        "filing_fiscal_period": fact.filing_fiscal_period,
        "value_origin": fact.value_origin,
        "status": fact.status.value,
        "flags": list(fact.flags),
        "formula": fact.formula,
        "source_fact_ids": list(fact.source_fact_ids),
        "mapping_version": fact.mapping_version,
        "parser_version": PARSER_VERSION,
        "knowledge_start": fact.knowledge_start,
    }


@dataclass(frozen=True)
class _EngineRun:
    raw_facts: list[RawFinancialFact]
    filing_ids: dict[str, uuid.UUID]
    report: NormalizationReport


async def _run_engine(session: AsyncSession, issuer_id: uuid.UUID) -> _EngineRun:
    """Load one issuer's raw facts and filing times and run the (pure) engine over them. Writes
    nothing: the normalizer and the review queue both start here."""

    cik = (
        await session.execute(
            select(IssuerIdentifier.id_value).where(
                IssuerIdentifier.issuer_id == issuer_id,
                IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value,
            )
        )
    ).scalar_one()
    filings = (
        (
            await session.execute(
                select(RegulatoryFiling).where(
                    RegulatoryFiling.issuer_id == issuer_id, RegulatoryFiling.source == "SEC"
                )
            )
        )
        .scalars()
        .all()
    )
    filing_ids = {f.source_filing_id: f.filing_id for f in filings}
    knowledge = {
        f.source_filing_id: knowledge_start(f.accepted_at, f.first_observed_at) for f in filings
    }
    amended = frozenset(f.source_filing_id for f in filings if is_amendment_form(f.form_type))

    raw_rows = (
        (
            await session.execute(
                select(RawFinancialFactRow).where(RawFinancialFactRow.issuer_id == issuer_id)
            )
        )
        .scalars()
        .all()
    )
    report = normalize(
        str(issuer_id),
        [_raw_from_row(r, cik) for r in raw_rows],
        knowledge,
        amended_accessions=amended,
    )

    return _EngineRun([_raw_from_row(r, cik) for r in raw_rows], filing_ids, report)


async def review_issuer(session: AsyncSession, issuer_id: uuid.UUID) -> list[ReviewItem]:
    """The review queue for one issuer (M8.78), from a pass that is not stored."""

    run = await _run_engine(session, issuer_id)
    return build_review(run.raw_facts, run.report)


async def normalize_issuer(
    session: AsyncSession, issuer_id: uuid.UUID, *, now: datetime
) -> NormalizationRunResult:
    inputs = await _run_engine(session, issuer_id)
    filing_ids = inputs.filing_ids
    report = inputs.report

    inserted = 0
    pending = [_row_values(f, issuer_id, filing_ids[f.accession]) for f in report.facts]
    for start in range(0, len(pending), BATCH):
        result = await session.execute(
            insert(NormalizedFinancialFactRow)
            .values(pending[start : start + BATCH])
            .on_conflict_do_nothing(index_elements=["normalized_fact_id"])
            .returning(NormalizedFinancialFactRow.normalized_fact_id)
        )
        inserted += len(result.all())

    superseded = await apply_supersession(session, issuer_id)

    excluded: dict[str, int] = defaultdict(int)
    for item in report.excluded:
        excluded[item.status.value] += 1
    run = NormalizationRunRow(
        issuer_id=issuer_id,
        started_at=now,
        finished_at=now,
        mapping_version=MAPPING_VERSION,
        parser_version=PARSER_VERSION,
        summary={
            "facts_inserted": inserted,
            "facts_total": len(report.facts),
            "superseded": superseded,
            "excluded": dict(excluded),
            "unanchored": len(report.unanchored),
            "missing_prior": len(report.missing_prior),
        },
    )
    session.add(run)
    await session.flush()
    return NormalizationRunResult(
        run_id=run.run_id,
        facts_inserted=inserted,
        facts_total=len(report.facts),
        superseded=superseded,
        excluded=dict(excluded),
        unanchored=len(report.unanchored),
        missing_prior=len(report.missing_prior),
    )


def _key(row: NormalizedFinancialFactRow) -> tuple[object, ...]:
    # the mapping version is part of the key: a reprocessed value is a different reading of the same
    # filing, not a restatement, and must never supersede (or be superseded by) the other version
    return (
        row.mapping_version,
        row.canonical_metric,
        row.period_start,
        row.period_end,
        row.instant_date,
        row.unit,
    )


async def apply_supersession(session: AsyncSession, issuer_id: uuid.UUID) -> int:
    """Recompute knowledge_end / SUPERSEDED for every REPORTED fact of the issuer. Returns how
    many rows are superseded after the pass."""

    rows = (
        (
            await session.execute(
                select(NormalizedFinancialFactRow, RegulatoryFiling.source_filing_id)
                .join(
                    RegulatoryFiling,
                    RegulatoryFiling.filing_id == NormalizedFinancialFactRow.filing_id,
                )
                .where(
                    NormalizedFinancialFactRow.issuer_id == issuer_id,
                    NormalizedFinancialFactRow.value_origin == "REPORTED",
                    NormalizedFinancialFactRow.status.in_(("NORMALIZED", "SUPERSEDED")),
                )
            )
        )
        .tuples()
        .all()
    )
    grouped: dict[tuple[object, ...], list[tuple[NormalizedFinancialFactRow, str]]] = defaultdict(
        list
    )
    for row, accession in rows:
        grouped[_key(row)].append((row, accession))

    superseded = 0
    for members in grouped.values():
        first = members[0][0]
        key = FactKey(
            str(issuer_id),
            first.canonical_metric,
            first.period_start,
            first.period_end,
            first.instant_date,
            first.unit,
        )
        known = [
            KnownFact(key, row.value, accession, str(row.normalized_fact_id), row.knowledge_start)
            for row, accession in members
            if row.value is not None
        ]
        end_by_accession: dict[str, datetime | None] = {}
        for version in build_versions(known):
            for accession in (version.accession, *version.confirmed_by):
                end_by_accession[accession] = version.knowledge_end
        for row, accession in members:
            end = end_by_accession.get(accession)
            row.knowledge_end = end
            row.status = "NORMALIZED" if end is None else NormalizationStatus.SUPERSEDED.value
            superseded += end is not None
    await session.flush()
    return superseded


async def value_as_of(
    session: AsyncSession,
    issuer_id: uuid.UUID,
    *,
    metric: str,
    unit: str,
    mode: QueryMode,
    period_end: date,
    period_start: date | None = None,
    as_of: datetime | None = None,
) -> NormalizedFinancialFactRow | None:
    """The point-in-time read (M8.67): the row whose value was current under ``mode``. Derived and
    ambiguous facts are not part of the reported-value history.

    A quarter and the year-to-date total that ends the same day share a ``period_end`` and are two
    different facts. When ``period_end`` matches more than one period this refuses to guess and asks
    for ``period_start``, instead of folding both into one history."""

    rows = (
        (
            await session.execute(
                select(NormalizedFinancialFactRow).where(
                    NormalizedFinancialFactRow.issuer_id == issuer_id,
                    NormalizedFinancialFactRow.canonical_metric == metric,
                    NormalizedFinancialFactRow.unit == unit,
                    NormalizedFinancialFactRow.period_end == period_end,
                    NormalizedFinancialFactRow.value_origin == "REPORTED",
                    NormalizedFinancialFactRow.value.is_not(None),
                    NormalizedFinancialFactRow.mapping_version
                    == current_mapping_version(issuer_id),
                    *(
                        [NormalizedFinancialFactRow.period_start == period_start]
                        if period_start is not None
                        else []
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return None
    if len({(r.period_start, r.instant_date) for r in rows}) > 1:
        raise ValueError(
            f"period_end {period_end} matches several periods of {metric!r}; pass period_start"
        )
    first = rows[0]
    key = FactKey(
        str(issuer_id), metric, first.period_start, first.period_end, first.instant_date, unit
    )
    by_id = {str(r.normalized_fact_id): r for r in rows}
    known = [
        KnownFact(
            key,
            r.value,  # type: ignore[arg-type]  # filtered to non-null above
            str(r.normalized_fact_id),
            str(r.normalized_fact_id),
            r.knowledge_start,
        )
        for r in rows
    ]
    version = select_version(build_versions(known), mode, as_of)
    return None if version is None else by_id[version.source_fact_id]
