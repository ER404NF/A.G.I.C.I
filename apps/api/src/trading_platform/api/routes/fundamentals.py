"""Filings and fundamentals, read only (M8.65-M8.68). Owner-only.

Served: an issuer's filing history, one filing, the facts attached to a filing, one metric's series
and a per-metric overview. ``period=ttm`` (M8.38) is computed on read from the quarters that were
knowable under the chosen mode, so it inherits the point-in-time guarantee; each result carries its
formula, formula version, input fact ids and the time it was calculated, and a window that cannot be
summed (a missing quarter, a currency change, an unreconciled fiscal-calendar transition) is
returned UNAVAILABLE with the reason. Not served yet, and rejected with a stated reason rather than
ignored: ``currency`` other than ``reported`` (M8.62), ``consolidation`` (the SEC company-facts
source carries no scope), and the document, diff, statement and event endpoints (their tables do
not exist).

Point-in-time (M8.67): ``as_of`` alone means "what was knowable then", so the example in the spec,
``?as_of=2025-05-01T14:00:00Z``, cannot return a restatement filed in 2026. A later filing is not
even hinted at: see ``fundamentals/queries.py``. Values are decimal strings, never floats.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.fundamentals.diff import DiffMode, FactView, compare
from trading_platform.fundamentals.domain.filings import V1_FORMS, is_amendment_form
from trading_platform.fundamentals.models import (
    CompanyEventRow,
    FilingDocumentRow,
    NormalizedFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.normalization.mappings import METRICS
from trading_platform.fundamentals.normalization.pointintime import QueryMode, knowledge_start
from trading_platform.fundamentals.queries import (
    AmendmentFilter,
    MetricPoint,
    PeriodFilter,
    TtmWindow,
    filing_facts,
    list_events,
    list_filings,
    metric_points,
    ttm_supported,
    ttm_windows,
)
from trading_platform.instruments.models import Issuer

router = APIRouter(tags=["fundamentals"])

PERIOD_NOTE = (
    "Balance-sheet values are as-of dates, not periods, so they appear under both quarterly and "
    "annual; six- and nine-month cumulative durations appear only when `period` is omitted."
)


# -- output models --------------------------------------------------------------------------------
class FilingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filing_id: uuid.UUID
    issuer_id: uuid.UUID
    source: str
    accession: str
    form_type: str
    is_amendment: bool
    in_v1_scope: bool
    filed_date: date
    accepted_at: UtcDatetime | None
    first_observed_at: UtcDatetime
    knowledge_start: UtcDatetime
    report_period_start: date | None
    report_period_end: date | None
    fiscal_year: int | None
    fiscal_period: str | None
    consolidation_scope: str | None
    primary_document: str | None
    primary_document_url: str | None
    items: str | None
    is_xbrl: bool | None
    is_inline_xbrl: bool | None
    amendment_of: uuid.UUID | None
    parse_status: str | None
    languages: list[str]  # of the stored documents (M8.44); empty when the source states none


class FilingListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: uuid.UUID
    total: int
    limit: int
    offset: int
    filings: list[FilingOut]


class SourceOut(BaseModel):
    """M8.68: the structure AI and tooling receive instead of a naked number."""

    model_config = ConfigDict(extra="forbid")

    regulator: str
    filing_id: uuid.UUID
    accession: str
    form: str
    concept: str | None
    source_fact_id: str | None
    url: str | None


class MetricPointOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str
    value: str
    unit: str
    origin: str
    status: str
    period_start: date | None
    period_end: date | None
    instant_date: date | None
    period_semantics: str
    flags: list[str]
    formula: str | None
    knowledge_start: UtcDatetime
    knowledge_end: UtcDatetime | None
    confirmed_by: list[str]
    source_fact_ids: list[str]
    source: SourceOut


class MetricResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: uuid.UUID
    metric: str
    knowledge_mode: Literal["point_in_time", "latest"]
    as_of: UtcDatetime | None
    period: str | None
    currency: Literal["reported"] = "reported"
    points: list[MetricPointOut]
    note: str = PERIOD_NOTE


class DerivedPointOut(BaseModel):
    """A value computed here from reported ones, never "reported by the company" (M8.37). When it
    cannot be computed it is UNAVAILABLE with a machine-readable reason, never zero (M8.64)."""

    model_config = ConfigDict(extra="forbid")

    metric: str
    status: Literal["COMPUTED", "UNAVAILABLE"]
    origin: Literal["DERIVED"] = "DERIVED"
    value: str | None
    unit: str | None
    reason: str | None
    quarter_end: date | None  # the quarter this trailing window ends on
    period_start: date | None
    period_end: date | None
    flags: list[str]
    formula: str
    formula_version: str
    input_fact_ids: list[str]
    calculated_at: UtcDatetime
    knowledge_start: UtcDatetime | None


class TtmMetricResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: uuid.UUID
    metric: str
    result_metric: str
    knowledge_mode: Literal["point_in_time", "latest"]
    as_of: UtcDatetime | None
    period: Literal["ttm"] = "ttm"
    currency: Literal["reported"] = "reported"
    points: list[DerivedPointOut]


class TtmFundamentalsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: uuid.UUID
    knowledge_mode: Literal["point_in_time", "latest"]
    as_of: UtcDatetime | None
    period: Literal["ttm"] = "ttm"
    currency: Literal["reported"] = "reported"
    metrics: dict[str, list[DerivedPointOut]]


class FundamentalsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: uuid.UUID
    knowledge_mode: Literal["point_in_time", "latest"]
    as_of: UtcDatetime | None
    period: str | None
    currency: Literal["reported"] = "reported"
    metrics: dict[str, list[MetricPointOut]]
    note: str = PERIOD_NOTE


class EventOut(BaseModel):
    """M8.52. The dates are separate on purpose (M8.53): ``occurred_at`` is the announcement,
    ``observed_at`` is when we first saw it, ``effective_date`` is what it is about, and anything
    else event-specific is in ``payload``."""

    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID
    issuer_id: uuid.UUID
    instrument_id: uuid.UUID | None
    source: str
    source_event_id: str
    event_type: str
    occurred_at: UtcDatetime | None
    observed_at: UtcDatetime
    knowledge_start: UtcDatetime
    effective_date: date | None
    title: str | None
    summary: str | None
    source_url: str
    raw_artifact_id: uuid.UUID | None
    payload: dict[str, Any] | None
    parser_version: str | None
    supersedes_event_id: uuid.UUID | None


class EventListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: uuid.UUID
    knowledge_mode: Literal["point_in_time", "latest"]
    as_of: UtcDatetime | None
    total: int
    limit: int
    offset: int
    events: list[EventOut]


class DiffFactOut(BaseModel):
    """One side of a comparison: the canonical value a filing carries, with its period and source
    concept. ``origin`` keeps filed values apart from ones derived here (M8.33)."""

    model_config = ConfigDict(extra="forbid")

    value: str
    unit: str
    period_start: date | None
    period_end: date | None
    instant_date: date | None
    period_semantics: str
    origin: str
    concept: str | None
    normalized_fact_id: str


class DiffLineOut(BaseModel):
    """M8.34: the change, and the context a bare number change would lack."""

    model_config = ConfigDict(extra="forbid")

    metric: str
    change: Literal["CHANGED", "UNCHANGED", "ADDED", "REMOVED"]
    current: DiffFactOut | None
    previous: DiffFactOut | None
    absolute_change: str | None
    percent_change: str | None
    unit_changed: bool
    concept_changed: bool
    custom_standard_changed: bool
    period_length_changed: bool
    flags: list[str]


class DiffSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changed: int
    unchanged: int
    added: int
    removed: int


class DiffResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str
    current: FilingOut
    previous: FilingOut
    summary: DiffSummary
    warnings: list[str]
    lines: list[DiffLineOut]
    note: str = (
        "Canonical values of each filing as that filing carried them, including values a later "
        "filing replaced. Values derived here are marked origin=DERIVED. Narrative and document "
        "changes are not compared: no filing documents are stored yet."
    )


class FilingFactsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filing: FilingOut
    facts: list[MetricPointOut]
    note: str = (
        "Every normalized value this filing carries, including values a later filing replaced: "
        "this is what the filing said, not what is current."
    )


# -- mapping helpers ------------------------------------------------------------------------------
def _filing(row: RegulatoryFiling, languages: list[str] | None = None) -> FilingOut:
    return FilingOut(
        filing_id=row.filing_id,
        issuer_id=row.issuer_id,
        source=row.source,
        accession=row.source_filing_id,
        form_type=row.form_type,
        is_amendment=is_amendment_form(row.form_type),
        in_v1_scope=row.form_type in V1_FORMS,
        filed_date=row.filed_date,
        accepted_at=row.accepted_at,
        first_observed_at=row.first_observed_at,
        knowledge_start=knowledge_start(row.accepted_at, row.first_observed_at),
        report_period_start=row.report_period_start,
        report_period_end=row.report_period_end,
        fiscal_year=row.fiscal_year,
        fiscal_period=row.fiscal_period,
        consolidation_scope=row.consolidation_scope,
        primary_document=row.primary_document,
        primary_document_url=row.primary_document_url,
        items=row.items,
        is_xbrl=row.is_xbrl,
        is_inline_xbrl=row.is_inline_xbrl,
        amendment_of=row.amendment_of,
        parse_status=row.parse_status,
        languages=languages or [],
    )


async def _languages(
    session: AsyncSession, filing_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    rows = await session.execute(
        select(FilingDocumentRow.filing_id, FilingDocumentRow.language)
        .where(FilingDocumentRow.filing_id.in_(filing_ids), FilingDocumentRow.language.is_not(None))
        .distinct()
        .order_by(FilingDocumentRow.filing_id, FilingDocumentRow.language)
    )
    found: dict[uuid.UUID, list[str]] = {}
    for filing_id, language in rows.all():
        found.setdefault(filing_id, []).append(str(language))
    return found


def _point_out(
    fact: NormalizedFinancialFactRow,
    filing: RegulatoryFiling,
    *,
    status: str,
    concept: str | None,
    knowledge_end: datetime | None,
    confirmed_by: tuple[str, ...],
) -> MetricPointOut:
    if fact.value is None:  # only valued rows are ever selected; a null here is a query bug
        raise ValueError(f"normalized fact {fact.normalized_fact_id} has no value")
    reported = fact.value_origin == "REPORTED"
    return MetricPointOut(
        metric=fact.canonical_metric,
        value=format(fact.value, "f"),
        unit=fact.unit,
        origin=fact.value_origin,
        status=status,
        period_start=fact.period_start,
        period_end=fact.period_end,
        instant_date=fact.instant_date,
        period_semantics=fact.period_semantics,
        flags=list(fact.flags),
        formula=fact.formula,
        knowledge_start=fact.knowledge_start,
        knowledge_end=knowledge_end,
        confirmed_by=list(confirmed_by),
        source_fact_ids=[str(s) for s in fact.source_fact_ids],
        source=SourceOut(
            regulator=filing.source,
            filing_id=filing.filing_id,
            accession=filing.source_filing_id,
            form=filing.form_type,
            concept=concept,
            source_fact_id=str(fact.source_fact_ids[0])
            if reported and fact.source_fact_ids
            else None,
            url=filing.primary_document_url,
        ),
    )


def _point(point: MetricPoint) -> MetricPointOut:
    # The stored status says what is true NOW (a later filing may have replaced this value). A
    # point-in-time read must not learn that, so the status is derived from the history that was
    # visible to the read: a version it selected is current in that history by definition.
    derived = point.fact.value_origin == "DERIVED"
    status = "DERIVED" if derived else ("SUPERSEDED" if point.knowledge_end else "NORMALIZED")
    return _point_out(
        point.fact,
        point.filing,
        status=status,
        concept=point.concept,
        knowledge_end=point.knowledge_end,
        confirmed_by=point.confirmed_by,
    )


# -- parameter handling ---------------------------------------------------------------------------
def _resolve_knowledge(
    as_of: datetime | None, knowledge_mode: Literal["point_in_time", "latest"] | None
) -> tuple[QueryMode, datetime | None, Literal["point_in_time", "latest"]]:
    """``as_of`` alone means point in time; no parameters mean the latest we hold. A request that
    contradicts itself is refused instead of being quietly resolved one way."""

    if as_of is not None and as_of.tzinfo is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`as_of` must include a time zone.")
    if knowledge_mode == "latest" and as_of is not None:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "`as_of` cannot be combined with knowledge_mode=latest; use point_in_time.",
        )
    if knowledge_mode == "point_in_time" and as_of is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "knowledge_mode=point_in_time needs `as_of`.")
    if as_of is not None:
        return QueryMode.AS_FILED_AT, as_of, "point_in_time"
    return QueryMode.LATEST_KNOWN, None, "latest"


def _resolve_period(period: Literal["quarterly", "annual"] | None) -> PeriodFilter | None:
    return None if period is None else PeriodFilter(period)


def _derived(window: TtmWindow) -> DerivedPointOut:
    result = window.result
    return DerivedPointOut(
        metric=result.metric,
        status=result.status.value,  # type: ignore[arg-type]  # the two enums share their values
        value=None if result.value is None else format(result.value, "f"),
        unit=result.unit,
        reason=None if result.reason is None else result.reason.value,
        quarter_end=window.quarter_end,
        period_start=result.period_start,
        period_end=result.period_end,
        flags=list(result.flags),
        formula=result.formula,
        formula_version=result.formula_version,
        input_fact_ids=list(result.input_fact_ids),
        calculated_at=result.calculated_at,
        knowledge_start=result.knowledge_start,
    )


def _in_range(window: TtmWindow, lo: date | None, hi: date | None) -> bool:
    end = window.quarter_end
    if end is None:
        return lo is None and hi is None
    return (lo is None or end >= lo) and (hi is None or end <= hi)


def _check_unsupported(currency: str | None, consolidation: str | None) -> None:
    if currency not in (None, "reported"):
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "Only currency=reported is served: currency conversion is not built.",
        )
    if consolidation is not None:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "`consolidation` is not served: the SEC company-facts source carries no consolidation "
            "scope to filter on.",
        )


def _check_range(lo: date | None, hi: date | None, name: str) -> None:
    if lo and hi and lo > hi:
        raise ApiError(ErrorCode.VALIDATION_ERROR, f"`{name}_from` must not be after `{name}_to`.")


async def _require_issuer(session: AsyncSession, issuer_id: uuid.UUID) -> None:
    if await session.get(Issuer, issuer_id) is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Issuer not found.")


# -- routes ---------------------------------------------------------------------------------------
@router.get("/issuers/{issuer_id}/filings", response_model=FilingListResponse)
async def issuer_filings(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    issuer_id: uuid.UUID,
    source: Annotated[str | None, Query(max_length=32)] = None,
    form: Annotated[str | None, Query(max_length=32)] = None,
    filed_from: Annotated[date | None, Query(alias="from")] = None,
    filed_to: Annotated[date | None, Query(alias="to")] = None,
    amendments: AmendmentFilter = AmendmentFilter.INCLUDE,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FilingListResponse:
    _check_range(filed_from, filed_to, "filed")
    await _require_issuer(session, issuer_id)
    rows, total = await list_filings(
        session,
        issuer_id,
        source=source,
        form=form,
        filed_from=filed_from,
        filed_to=filed_to,
        amendments=amendments,
        limit=limit,
        offset=offset,
    )
    languages = await _languages(session, [r.filing_id for r in rows])
    return FilingListResponse(
        issuer_id=issuer_id,
        total=total,
        limit=limit,
        offset=offset,
        filings=[_filing(r, languages.get(r.filing_id)) for r in rows],
    )


@router.get("/filings/{filing_id}", response_model=FilingOut)
async def get_filing(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    filing_id: uuid.UUID,
) -> FilingOut:
    row = await session.get(RegulatoryFiling, filing_id)
    if row is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Filing not found.")
    return _filing(row, (await _languages(session, [filing_id])).get(filing_id))


def _view(row: NormalizedFinancialFactRow, concept: str | None) -> FactView:
    if row.value is None:
        raise ValueError(f"normalized fact {row.normalized_fact_id} has no value")
    return FactView(
        metric=row.canonical_metric,
        unit=row.unit,
        value=row.value,
        period_start=row.period_start,
        period_end=row.period_end,
        instant_date=row.instant_date,
        period_semantics=row.period_semantics,
        origin=row.value_origin,
        concept=concept,
        normalized_fact_id=str(row.normalized_fact_id),
    )


def _diff_fact(view: FactView | None) -> DiffFactOut | None:
    if view is None:
        return None
    return DiffFactOut(
        value=format(view.value, "f"),
        unit=view.unit,
        period_start=view.period_start,
        period_end=view.period_end,
        instant_date=view.instant_date,
        period_semantics=view.period_semantics,
        origin=view.origin,
        concept=view.concept,
        normalized_fact_id=view.normalized_fact_id,
    )


@router.get("/filings/{filing_id}/diff", response_model=DiffResponse)
async def filing_diff(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    filing_id: uuid.UUID,
    against: uuid.UUID,
    mode: Literal[
        "filing_vs_previous_version", "amendment_diff", "period_over_period", "year_over_year"
    ] = "filing_vs_previous_version",
    as_of: datetime | None = None,
) -> DiffResponse:
    """Compare this filing's numbers with another filing of the same issuer (M8.33, M8.34).

    ``against`` is the filing to compare with ("previous"); this one is the "current". The two
    same-period modes show what this filing says about the periods the other reported (a
    restatement, an amendment); the period modes set each filing's own reporting period against the
    other's. ``amendment_diff`` needs the current filing to be an amendment.

    With ``as_of`` the comparison uses only what was knowable then (M8.67): a filing first knowable
    later does not exist yet, and neither does any fact version.
    """

    if filing_id == against:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "A filing cannot be compared with itself.")
    current = await session.get(RegulatoryFiling, filing_id)
    previous = await session.get(RegulatoryFiling, against)
    if current is None or previous is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Filing not found.")
    if as_of is not None:
        _resolve_knowledge(as_of, None)  # refuses a moment without a time zone
        moment = as_of
        if any(
            max(row.accepted_at or row.first_observed_at, row.first_observed_at) > moment
            for row in (current, previous)
        ):
            raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Filing not found.")

    async def known(row: RegulatoryFiling) -> list[FactView]:
        return [
            _view(fact, concept)
            for fact, concept in await filing_facts(session, row.filing_id, row.issuer_id)
            if as_of is None or fact.knowledge_start <= as_of
        ]

    if current.issuer_id != previous.issuer_id:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "Only filings of the same issuer can be compared."
        )
    chosen = DiffMode(mode.upper())
    if chosen is DiffMode.AMENDMENT_DIFF and not is_amendment_form(current.form_type):
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "amendment_diff needs the current filing to be an amendment, "
            f"not a {current.form_type}.",
        )
    result = compare(
        chosen,
        await known(current),
        await known(previous),
        current_report_end=current.report_period_end,
        previous_report_end=previous.report_period_end,
    )
    counts = result.counts()
    return DiffResponse(
        mode=chosen.value,
        current=_filing(current),
        previous=_filing(previous),
        summary=DiffSummary(
            changed=counts["CHANGED"],
            unchanged=counts["UNCHANGED"],
            added=counts["ADDED"],
            removed=counts["REMOVED"],
        ),
        warnings=list(result.warnings),
        lines=[
            DiffLineOut(
                metric=line.metric,
                change=line.change.value,  # type: ignore[arg-type]  # the enums share their values
                current=_diff_fact(line.current),
                previous=_diff_fact(line.previous),
                absolute_change=None
                if line.absolute_change is None
                else format(line.absolute_change, "f"),
                percent_change=None
                if line.percent_change is None
                else format(line.percent_change, "f"),
                unit_changed=line.unit_changed,
                concept_changed=line.concept_changed,
                custom_standard_changed=line.custom_standard_changed,
                period_length_changed=line.period_length_changed,
                flags=list(line.flags),
            )
            for line in result.lines
        ],
    )


@router.get("/filings/{filing_id}/facts", response_model=FilingFactsResponse)
async def get_filing_facts(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    filing_id: uuid.UUID,
) -> FilingFactsResponse:
    row = await session.get(RegulatoryFiling, filing_id)
    if row is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Filing not found.")
    facts = await filing_facts(session, filing_id, row.issuer_id)
    return FilingFactsResponse(
        filing=_filing(row),
        facts=[
            _point_out(
                fact,
                row,
                status=fact.status,
                concept=concept,
                knowledge_end=fact.knowledge_end,
                confirmed_by=(),
            )
            for fact, concept in facts
        ],
    )


def _event(row: CompanyEventRow) -> EventOut:
    known = row.observed_at if row.occurred_at is None else max(row.occurred_at, row.observed_at)
    return EventOut(
        event_id=row.event_id,
        issuer_id=row.issuer_id,
        instrument_id=row.instrument_id,
        source=row.source,
        source_event_id=row.source_event_id,
        event_type=row.event_type,
        occurred_at=row.occurred_at,
        observed_at=row.observed_at,
        knowledge_start=known,
        effective_date=row.effective_date,
        title=row.title,
        summary=row.summary,
        source_url=row.source_url,
        raw_artifact_id=row.raw_artifact_id,
        payload=row.payload,
        parser_version=row.parser_version,
        supersedes_event_id=row.supersedes_event_id,
    )


@router.get("/issuers/{issuer_id}/events", response_model=EventListResponse)
async def issuer_events(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    issuer_id: uuid.UUID,
    source: Annotated[str | None, Query(max_length=32)] = None,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
    event_from: Annotated[date | None, Query(alias="from")] = None,
    event_to: Annotated[date | None, Query(alias="to")] = None,
    as_of: datetime | None = None,
    knowledge_mode: Literal["point_in_time", "latest"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EventListResponse:
    """The company timeline, newest first. With ``as_of`` it shows only what was knowable then."""

    _, moment, label = _resolve_knowledge(as_of, knowledge_mode)
    _check_range(event_from, event_to, "event")
    await _require_issuer(session, issuer_id)
    rows, total = await list_events(
        session,
        issuer_id,
        source=source,
        event_type=event_type,
        event_from=event_from,
        event_to=event_to,
        as_of=moment,
        limit=limit,
        offset=offset,
    )
    return EventListResponse(
        issuer_id=issuer_id,
        knowledge_mode=label,
        as_of=moment,
        total=total,
        limit=limit,
        offset=offset,
        events=[_event(r) for r in rows],
    )


@router.get(
    "/issuers/{issuer_id}/metrics/{metric}",
    response_model=MetricResponse | TtmMetricResponse,
)
async def issuer_metric(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    issuer_id: uuid.UUID,
    metric: str,
    period: Literal["quarterly", "annual", "ttm"] | None = None,
    as_of: datetime | None = None,
    knowledge_mode: Literal["point_in_time", "latest"] | None = None,
    currency: str | None = None,
    consolidation: str | None = None,
    unit: Annotated[str | None, Query(max_length=32)] = None,
    period_from: date | None = None,
    period_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> MetricResponse | TtmMetricResponse:
    if metric not in METRICS:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, f"Unknown metric {metric!r}.")
    mode, moment, label = _resolve_knowledge(as_of, knowledge_mode)
    _check_unsupported(currency, consolidation)
    _check_range(period_from, period_to, "period")
    if period == "ttm":
        if not ttm_supported(metric):
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                f"period=ttm is not defined for {metric!r}: only additive currency flows can be "
                "summed over four quarters (not per-share values, share counts or balances).",
            )
        await _require_issuer(session, issuer_id)
        # every quarter is read, whatever the range: a window needs the three before it
        quarters = await metric_points(
            session,
            issuer_id,
            mode=mode,
            as_of=moment,
            metric=metric,
            unit=unit,
            period=PeriodFilter.QUARTERLY,
        )
        windows = [
            w
            for w in ttm_windows(metric, quarters, clock.now())
            if _in_range(w, period_from, period_to)
        ]
        return TtmMetricResponse(
            issuer_id=issuer_id,
            metric=metric,
            result_metric=f"ttm_{metric}",
            knowledge_mode=label,
            as_of=moment,
            points=[_derived(w) for w in windows[-limit:]],
        )
    period_filter = _resolve_period(period)
    await _require_issuer(session, issuer_id)
    points = await metric_points(
        session,
        issuer_id,
        mode=mode,
        as_of=moment,
        metric=metric,
        unit=unit,
        period=period_filter,
        reference_from=period_from,
        reference_to=period_to,
    )
    return MetricResponse(
        issuer_id=issuer_id,
        metric=metric,
        knowledge_mode=label,
        as_of=moment,
        period=period,
        points=[_point(p) for p in points[-limit:]],  # the newest `limit`, still oldest first
    )


@router.get(
    "/issuers/{issuer_id}/fundamentals",
    response_model=FundamentalsResponse | TtmFundamentalsResponse,
)
async def issuer_fundamentals(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    issuer_id: uuid.UUID,
    period: Literal["quarterly", "annual", "ttm"] | None = None,
    as_of: datetime | None = None,
    knowledge_mode: Literal["point_in_time", "latest"] | None = None,
    currency: str | None = None,
    consolidation: str | None = None,
    periods: Annotated[int, Query(ge=1, le=20)] = 1,
) -> FundamentalsResponse | TtmFundamentalsResponse:
    """Per metric, the newest ``periods`` values that were knowable under the chosen mode."""

    mode, moment, label = _resolve_knowledge(as_of, knowledge_mode)
    _check_unsupported(currency, consolidation)
    await _require_issuer(session, issuer_id)
    if period == "ttm":
        quarters = await metric_points(
            session, issuer_id, mode=mode, as_of=moment, period=PeriodFilter.QUARTERLY
        )
        now = clock.now()
        names = sorted(
            {p.fact.canonical_metric for p in quarters if ttm_supported(p.fact.canonical_metric)}
        )
        return TtmFundamentalsResponse(
            issuer_id=issuer_id,
            knowledge_mode=label,
            as_of=moment,
            metrics={
                name: [_derived(w) for w in ttm_windows(name, quarters, now)[-periods:]]
                for name in names
            },
        )
    points = await metric_points(
        session, issuer_id, mode=mode, as_of=moment, period=_resolve_period(period)
    )
    by_metric: dict[str, list[MetricPointOut]] = defaultdict(list)
    for p in points:
        by_metric[p.fact.canonical_metric].append(_point(p))
    return FundamentalsResponse(
        issuer_id=issuer_id,
        knowledge_mode=label,
        as_of=moment,
        period=period,
        metrics={name: items[-periods:] for name, items in sorted(by_metric.items())},
    )
