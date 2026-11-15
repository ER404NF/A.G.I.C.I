"""Read side of M8 (M8.65-M8.68): filings, and metric values with provenance.

Point-in-time reads (M8.67) are leak-proof by construction: when the caller asks what was known at
``as_of``, every fact version that only became knowable AFTER ``as_of`` is removed BEFORE the
version history is built. A restatement filed later therefore cannot supply the value, cannot end
the earlier version's life, and cannot even appear as a confirmation, so nothing in the answer
tells the reader a later filing exists. ``LATEST_KNOWN`` is the only mode that sees everything we
hold.

Reported and derived values never share a history: a derived quarter is its own series, labelled
DERIVED, with the formula and the inputs it came from (M8.58, M8.68).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.domain.facts import PeriodType
from trading_platform.fundamentals.domain.filings import AMENDMENT_SUFFIX
from trading_platform.fundamentals.models import (
    CompanyEventRow,
    NormalizedFinancialFactRow,
    RawFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.normalization.mappings import METRICS
from trading_platform.fundamentals.normalization.metrics import DerivedValue, MetricInput, ttm
from trading_platform.fundamentals.normalization.periods import PeriodSemantics
from trading_platform.fundamentals.normalization.pointintime import (
    FactKey,
    FactVersion,
    KnownFact,
    QueryMode,
    build_versions,
    select_version,
)
from trading_platform.fundamentals.normalization.units import UnitFamily
from trading_platform.fundamentals.versions import current_mapping_version

# A normalized row that carries a value. AMBIGUOUS rows have none and are never served as a number.
_SERVABLE_STATUSES = ("NORMALIZED", "SUPERSEDED", "DERIVED")


class AmendmentFilter(StrEnum):
    INCLUDE = "include"
    EXCLUDE = "exclude"
    ONLY = "only"


class PeriodFilter(StrEnum):
    """Which duration facts a series keeps. Balance-sheet values are as-of dates rather than
    periods, so they belong to either view and are always kept; cumulative year-to-date durations
    (six and nine months) belong to neither and appear only when no filter is given."""

    QUARTERLY = "quarterly"
    ANNUAL = "annual"


_PERIOD_SEMANTICS: dict[PeriodFilter, tuple[str, ...]] = {
    PeriodFilter.QUARTERLY: ("QUARTER_ONLY", "INSTANT"),
    PeriodFilter.ANNUAL: ("ANNUAL", "INSTANT"),
}


# -- filings (M8.65) ------------------------------------------------------------------------------
async def list_filings(
    session: AsyncSession,
    issuer_id: uuid.UUID,
    *,
    source: str | None = None,
    form: str | None = None,
    filed_from: date | None = None,
    filed_to: date | None = None,
    amendments: AmendmentFilter = AmendmentFilter.INCLUDE,
    as_of: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[RegulatoryFiling], int]:
    """Newest first (filed date, then acceptance time), plus the total that match the filters.

    A filing is KNOWABLE from the later of its acceptance and our first sight of it (the same rule
    as ``knowledge_start``), so ``as_of`` keeps only filings known by then: a read as of last year
    cannot list a filing we first saw this month.
    """

    if as_of is not None and as_of.tzinfo is None:
        raise ValueError("a point-in-time read needs a timezone-aware as_of")
    conditions = [RegulatoryFiling.issuer_id == issuer_id]
    if as_of is not None:
        # GREATEST ignores NULLs, so a filing with no acceptance time is known from first sight
        known = func.greatest(RegulatoryFiling.accepted_at, RegulatoryFiling.first_observed_at)
        conditions.append(known <= as_of)
    if source:
        conditions.append(RegulatoryFiling.source == source)
    if form:
        conditions.append(RegulatoryFiling.form_type == form)
    if filed_from:
        conditions.append(RegulatoryFiling.filed_date >= filed_from)
    if filed_to:
        conditions.append(RegulatoryFiling.filed_date <= filed_to)
    if amendments is AmendmentFilter.ONLY:
        conditions.append(RegulatoryFiling.form_type.like(f"%{AMENDMENT_SUFFIX}"))
    elif amendments is AmendmentFilter.EXCLUDE:
        conditions.append(RegulatoryFiling.form_type.not_like(f"%{AMENDMENT_SUFFIX}"))

    total = (
        await session.execute(select(func.count()).select_from(RegulatoryFiling).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(RegulatoryFiling)
                .where(*conditions)
                .order_by(
                    RegulatoryFiling.filed_date.desc(),
                    RegulatoryFiling.accepted_at.desc().nulls_last(),
                    RegulatoryFiling.source_filing_id.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def list_events(
    session: AsyncSession,
    issuer_id: uuid.UUID,
    *,
    source: str | None = None,
    event_type: str | None = None,
    event_from: date | None = None,
    event_to: date | None = None,
    as_of: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[CompanyEventRow], int]:
    """An issuer's timeline, newest first, plus the total that match the filters.

    An event is KNOWABLE from the later of its announcement and our first sight of it (M8.31), so
    ``as_of`` keeps only events whose knowledge time is not after it: a read as of last year cannot
    show a filing we only saw this month. The date range filters on the event's own time (its
    announcement, or our first sight when the source gave none), as UTC days.
    """

    if as_of is not None and as_of.tzinfo is None:
        raise ValueError("a point-in-time read needs a timezone-aware as_of")
    when = func.coalesce(CompanyEventRow.occurred_at, CompanyEventRow.observed_at)
    # GREATEST ignores NULLs, so an event with no announcement time is known from first sight
    known = func.greatest(CompanyEventRow.occurred_at, CompanyEventRow.observed_at)
    conditions = [CompanyEventRow.issuer_id == issuer_id]
    if source:
        conditions.append(CompanyEventRow.source == source)
    if event_type:
        conditions.append(CompanyEventRow.event_type == event_type)
    if event_from:
        conditions.append(when >= datetime.combine(event_from, time.min, tzinfo=UTC))
    if event_to:
        conditions.append(
            when < datetime.combine(event_to + timedelta(days=1), time.min, tzinfo=UTC)
        )
    if as_of is not None:
        conditions.append(known <= as_of)
    total = (
        await session.execute(select(func.count()).select_from(CompanyEventRow).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(CompanyEventRow)
                .where(*conditions)
                .order_by(when.desc(), CompanyEventRow.source_event_id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def filing_facts(
    session: AsyncSession, filing_id: uuid.UUID, issuer_id: uuid.UUID
) -> list[tuple[NormalizedFinancialFactRow, str | None]]:
    """Every normalized fact that attaches to one filing, with its source concept. Includes the
    superseded ones: this is what the filing said, not what is current."""

    rows = (
        (
            await session.execute(
                select(NormalizedFinancialFactRow)
                .where(
                    NormalizedFinancialFactRow.filing_id == filing_id,
                    NormalizedFinancialFactRow.mapping_version
                    == current_mapping_version(issuer_id),
                    NormalizedFinancialFactRow.status.in_(_SERVABLE_STATUSES),
                    NormalizedFinancialFactRow.value.is_not(None),
                )
                .order_by(
                    NormalizedFinancialFactRow.canonical_metric,
                    NormalizedFinancialFactRow.period_end,
                    NormalizedFinancialFactRow.instant_date,
                    NormalizedFinancialFactRow.normalized_fact_id,
                )
            )
        )
        .scalars()
        .all()
    )
    concepts = await _concepts(session, rows)
    return [(row, concepts.get(_first_source(row))) for row in rows]


# -- metric values with provenance (M8.66-M8.68) --------------------------------------------------
@dataclass(frozen=True)
class MetricPoint:
    """One value of one metric for one period, as it stood under the requested knowledge mode."""

    fact: NormalizedFinancialFactRow
    filing: RegulatoryFiling
    knowledge_end: datetime | None
    confirmed_by: tuple[str, ...]  # accessions that later repeated the same value
    concept: str | None  # "taxonomy:concept" of the first source fact; None for derived values

    @property
    def reference_date(self) -> date | None:
        return self.fact.period_end or self.fact.instant_date


def _period_key(row: NormalizedFinancialFactRow) -> tuple[object, ...]:
    return (row.canonical_metric, row.period_start, row.period_end, row.instant_date, row.unit)


def _first_source(row: NormalizedFinancialFactRow) -> uuid.UUID | None:
    if row.value_origin != "REPORTED" or not row.source_fact_ids:
        return None
    try:
        return uuid.UUID(str(row.source_fact_ids[0]))
    except ValueError:
        return None


async def _concepts(
    session: AsyncSession, rows: Sequence[NormalizedFinancialFactRow]
) -> dict[uuid.UUID | None, str]:
    wanted = {sid for r in rows if (sid := _first_source(r)) is not None}
    if not wanted:
        return {}
    found = (
        await session.execute(
            select(
                RawFinancialFactRow.source_fact_id,
                RawFinancialFactRow.taxonomy,
                RawFinancialFactRow.concept,
            ).where(RawFinancialFactRow.source_fact_id.in_(wanted))
        )
    ).all()
    return {sid: f"{taxonomy}:{concept}" for sid, taxonomy, concept in found}


async def metric_points(
    session: AsyncSession,
    issuer_id: uuid.UUID,
    *,
    mode: QueryMode,
    as_of: datetime | None = None,
    metric: str | None = None,
    unit: str | None = None,
    period: PeriodFilter | None = None,
    reference_from: date | None = None,
    reference_to: date | None = None,
) -> list[MetricPoint]:
    """One point per (metric, period, unit, origin), oldest period first.

    ``mode`` is ``AS_FILED_AT`` (needs ``as_of``) or ``LATEST_KNOWN``. A period whose first value
    was not yet knowable at ``as_of`` is absent, never filled with a later value.
    """

    if mode is QueryMode.AS_FILED_AT:
        if as_of is None or as_of.tzinfo is None:
            raise ValueError("a point-in-time read needs a timezone-aware as_of")
    elif mode is QueryMode.ORIGINAL_ONLY:
        raise ValueError("the first-published view is not part of the API")

    reference = func.coalesce(
        NormalizedFinancialFactRow.period_end, NormalizedFinancialFactRow.instant_date
    )
    conditions = [
        NormalizedFinancialFactRow.issuer_id == issuer_id,
        NormalizedFinancialFactRow.mapping_version == current_mapping_version(issuer_id),
        NormalizedFinancialFactRow.status.in_(_SERVABLE_STATUSES),
        NormalizedFinancialFactRow.value.is_not(None),
    ]
    if metric:
        conditions.append(NormalizedFinancialFactRow.canonical_metric == metric)
    if unit:
        conditions.append(NormalizedFinancialFactRow.unit == unit)
    if period is not None:
        conditions.append(
            NormalizedFinancialFactRow.period_semantics.in_(_PERIOD_SEMANTICS[period])
        )
    if reference_from:
        conditions.append(reference >= reference_from)
    if reference_to:
        conditions.append(reference <= reference_to)
    if mode is QueryMode.AS_FILED_AT:
        # the leak guard: what only became knowable later is not in the history at all
        conditions.append(NormalizedFinancialFactRow.knowledge_start <= as_of)

    pairs = (
        await session.execute(
            select(NormalizedFinancialFactRow, RegulatoryFiling)
            .join(
                RegulatoryFiling,
                RegulatoryFiling.filing_id == NormalizedFinancialFactRow.filing_id,
            )
            .where(*conditions)
        )
    ).all()

    groups: dict[tuple[str, FactKey], list[tuple[NormalizedFinancialFactRow, RegulatoryFiling]]]
    groups = defaultdict(list)
    for fact, filing in pairs:
        key = FactKey(
            str(issuer_id),
            fact.canonical_metric,
            fact.period_start,
            fact.period_end,
            fact.instant_date,
            fact.unit,
        )
        groups[(fact.value_origin, key)].append((fact, filing))

    chosen: list[tuple[FactVersion, NormalizedFinancialFactRow, RegulatoryFiling]] = []
    for (_, key), members in groups.items():
        by_id = {str(fact.normalized_fact_id): (fact, filing) for fact, filing in members}
        known = [
            KnownFact(
                key,
                fact.value,  # type: ignore[arg-type]  # filtered to non-null above
                filing.source_filing_id,
                str(fact.normalized_fact_id),
                fact.knowledge_start,
            )
            for fact, filing in members
        ]
        version = select_version(build_versions(known), mode, as_of)
        if version is not None:
            fact, filing = by_id[version.source_fact_id]
            chosen.append((version, fact, filing))

    # A derived value never stands in for a filed one: once the filing that reports a period is
    # knowable, the derivation made earlier from year-to-date totals is no longer served.
    filed = {_period_key(fact) for _, fact, _ in chosen if fact.value_origin == "REPORTED"}
    chosen = [
        c for c in chosen if c[1].value_origin == "REPORTED" or _period_key(c[1]) not in filed
    ]

    concepts = await _concepts(session, [fact for _, fact, _ in chosen])
    points = [
        MetricPoint(
            fact=fact,
            filing=filing,
            knowledge_end=version.knowledge_end,
            confirmed_by=version.confirmed_by,
            concept=concepts.get(_first_source(fact)),
        )
        for version, fact, filing in chosen
    ]
    points.sort(
        key=lambda p: (
            p.fact.canonical_metric,
            p.reference_date or date.min,
            p.fact.period_start or date.min,
            p.fact.unit,
            p.fact.value_origin,
        )
    )
    return points


# -- trailing twelve months (M8.38) ---------------------------------------------------------------
def ttm_supported(metric: str) -> bool:
    """TTM is defined for additive currency flows only: not per-share values, share counts or
    balance-sheet instants."""

    definition = METRICS.get(metric)
    return (
        definition is not None
        and definition.unit_family is UnitFamily.CURRENCY
        and definition.period_type is PeriodType.DURATION
    )


def _input(point: MetricPoint) -> MetricInput:
    fact = point.fact
    if fact.value is None:
        raise ValueError(f"normalized fact {fact.normalized_fact_id} has no value")
    return MetricInput(
        metric=fact.canonical_metric,
        unit=fact.unit,
        value=fact.value,
        period_start=fact.period_start,
        period_end=fact.period_end,
        instant_date=fact.instant_date,
        semantics=PeriodSemantics(fact.period_semantics),
        fact_id=str(fact.normalized_fact_id),
        knowledge_start=fact.knowledge_start,
        value_origin=fact.value_origin,
        consolidation_scope=point.filing.consolidation_scope,
    )


@dataclass(frozen=True)
class TtmWindow:
    """One trailing-twelve-month result and the quarter it ends on. The quarter is stated even when
    the value is withheld, because an UNAVAILABLE result has no period of its own."""

    quarter_end: date | None
    result: DerivedValue


def ttm_windows(metric: str, points: Sequence[MetricPoint], now: datetime) -> list[TtmWindow]:
    """A trailing-twelve-month result for every quarter-only period, oldest first.

    ``points`` are what a point-in-time read selected for ``metric``, so a TTM is built only from
    quarters that were knowable then and is itself knowable from the latest of them. A quarter both
    derived and filed is already resolved by ``metric_points`` (the filed value wins); two values
    for one period that reach here anyway make the window unavailable (INCOMPATIBLE_PERIODS). The
    first three quarters have no full window and come back UNAVAILABLE (MISSING_QUARTER), as do
    windows with a gap, a currency change or an unreconciled fiscal-calendar transition: a withheld
    value says why instead of being absent.
    """

    ordered = sorted(
        (
            p
            for p in points
            if p.fact.canonical_metric == metric and p.fact.period_semantics == "QUARTER_ONLY"
        ),
        key=lambda p: (p.fact.period_end or date.min, p.fact.period_start or date.min, p.fact.unit),
    )
    inputs = [_input(p) for p in ordered]
    return [
        TtmWindow(inputs[i].period_end, ttm(metric, inputs[max(0, i - 3) : i + 1], now))
        for i in range(len(inputs))
    ]
