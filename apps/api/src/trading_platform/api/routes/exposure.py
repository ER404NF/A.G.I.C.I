"""Private physical exposure (ADR-0105). Owner-only; every change also requires CSRF.

Holdings and owner names travel in request and response bodies only. No address here has room for
one, because addresses end up in logs and browser history.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.core.clock import Clock
from trading_platform.core.geometry import IntensityGrid
from trading_platform.data_sources.providers.epa.facilities import FIRST_YEAR
from trading_platform.data_sources.providers.usgs.earthquakes import valid_event_id
from trading_platform.db.models.user import User
from trading_platform.exposure import policy, report
from trading_platform.exposure.collector import Collector, TooManyRequests, UserRequest
from trading_platform.exposure.holdings import (
    HoldingError,
    HoldingsService,
    MatchReason,
    NotFound,
    OwnerName,
)
from trading_platform.exposure.industries import industry
from trading_platform.exposure.models import FacilitySnapshotRow, FootprintRow, SourceCheckRow
from trading_platform.exposure.view import (
    Evidence,
    ExposureView,
    ViewError,
    industries_of,
    list_events,
    load_shape,
    shape_of,
    view_event,
)

router = APIRouter(prefix="/exposure", tags=["exposure"])

Owner = Annotated[User, Depends(require_owner)]
Session = Annotated[AsyncSession, Depends(get_db)]
Now = Annotated[Clock, Depends(get_clock)]
Csrf = Depends(require_csrf)
Kind = Literal["EARTHQUAKE", "WEATHER_ALERT", "STORM"]
Weight = Annotated[Decimal, Field(ge=0, le=100, allow_inf_nan=False)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# -- requests --------------------------------------------------------------------------------------


class ExposureSwitch(_Model):
    enabled: bool


class ExposureHoldingAdd(_Model):
    name: str = Field(min_length=1, max_length=400)
    ticker: str | None = Field(default=None, max_length=40)
    weight: Weight | None = None


class ExposureHoldingsImport(_Model):
    content: str = Field(min_length=1, max_length=1_000_000)
    apply: bool = False


class ExposureOwnerSearch(_Model):
    text: str = Field(min_length=1, max_length=200)


class ExposureMatchDecision(_Model):
    holding_id: uuid.UUID
    owner_name: str = Field(min_length=1, max_length=1000)
    is_match: bool
    basis: str = Field(min_length=1, max_length=1000)
    valid_from: date | None = None
    valid_to: date | None = None


class ExposureQuakeRequest(_Model):
    usgs_event_id: str = Field(min_length=5, max_length=32)


class ExposureYearRequest(_Model):
    year: int = Field(ge=FIRST_YEAR, le=2100)


# -- answers ---------------------------------------------------------------------------------------


class ExposureSourceOut(_Model):
    source_id: str
    name: str
    running: bool
    last_attempt_at: UtcDatetime | None
    last_success_at: UtcDatetime | None
    last_error: str | None
    stale: bool
    zone_only_alerts: int | None  # alerts that named zones only and are not shown


class ExposureFacilityYearOut(_Model):
    year: int
    sites: int
    saved_at: UtcDatetime


class ExposureRequestOut(_Model):
    request_id: uuid.UUID
    kind: str
    what: str
    state: str
    message: str | None
    asked_at: UtcDatetime


class ExposureStatusOut(_Model):
    enabled: bool
    collecting: bool  # False when this server does not run the collector
    sources: list[ExposureSourceOut]
    facility_years: list[ExposureFacilityYearOut]
    requests: list[ExposureRequestOut]
    limits: list[str]


class ExposureMatchOut(_Model):
    match_id: uuid.UUID
    owner_name: str
    is_match: bool
    basis: str
    valid_from: date | None
    valid_to: date | None
    confirmed_at: UtcDatetime


class ExposureHoldingOut(_Model):
    holding_id: uuid.UUID
    name: str
    ticker: str | None
    weight: str | None
    added_at: UtcDatetime
    matches: list[ExposureMatchOut]


class ExposureHoldingsOut(_Model):
    holdings: list[ExposureHoldingOut]


class ExposureImportLineOut(_Model):
    line: int
    name: str
    ticker: str | None
    weight: str | None
    problem: str | None


class ExposureImportOut(_Model):
    applied: bool
    good: int
    lines: list[ExposureImportLineOut]


class ExposureOwnerOut(_Model):
    name: str
    sites: int
    newest_year: int
    reason: MatchReason | None = None


class ExposureOwnersOut(_Model):
    owners: list[ExposureOwnerOut]


class ExposureEventOut(_Model):
    event_id: uuid.UUID
    kind: Kind
    source_event_id: str
    title: str
    started_at: UtcDatetime
    ends_at: UtcDatetime | None
    latitude: float | None
    longitude: float | None
    details: dict[str, Any]
    evidence: Evidence
    has_map: bool
    sites: int | None
    holding_ids: list[uuid.UUID]


class ExposureEventsOut(_Model):
    events: list[ExposureEventOut]


class ExposureOwnerShareOut(_Model):
    name: str
    share: str | None


class ExposureSiteOut(_Model):
    facility_id: int
    name: str
    city: str | None
    state: str | None
    latitude: float
    longitude: float
    industry_code: str
    industry: str
    value: float | None
    owners: list[ExposureOwnerShareOut]
    owner_note: str | None
    holding_ids: list[uuid.UUID]


class ExposureHoldingHitOut(_Model):
    holding_id: uuid.UUID
    name: str
    ticker: str | None
    weight: str | None
    sites: int
    highest: float | None
    known_later: bool


class ExposureUnmatchedOut(_Model):
    name: str
    sites: int


class ExposureRecordOut(_Model):
    evidence: Evidence
    source_updated_at: UtcDatetime | None
    observed_at: UtcDatetime


class ExposureFootprintOut(_Model):
    footprint_id: uuid.UUID
    product_id: str
    product_version: str | None
    review_status: str | None
    source_updated_at: UtcDatetime
    observed_at: UtcDatetime
    evidence: Evidence | None  # None: did not exist yet at the moment being viewed
    skipped_reason: str | None
    used: bool


class ExposureYearOut(_Model):
    year: int
    available: bool


class ExposureIndustryOut(_Model):
    code: str
    name: str
    sites: int


class ExposureCoverageOut(_Model):
    sites_in_year: int
    sites_without_location: int
    sites_in_mapped_area: int
    sites_affected: int
    affected_without_owner: int
    holdings: int
    holdings_without_match: int


class ExposureOut(_Model):
    event_id: uuid.UUID
    kind: Kind
    source_event_id: str
    title: str
    started_at: UtcDatetime
    ends_at: UtcDatetime | None
    latitude: float | None
    longitude: float | None
    details: dict[str, Any]
    as_of: UtcDatetime | None
    evidence: Evidence
    event_record: ExposureRecordOut
    footprint_record: ExposureRecordOut | None
    facility_record: ExposureRecordOut | None
    facility_year: int | None
    years: list[ExposureYearOut]
    footprints: list[ExposureFootprintOut]
    minimum: float | None
    sites: list[ExposureSiteOut]
    holdings: list[ExposureHoldingHitOut]
    unmatched_owners: list[ExposureUnmatchedOut]
    industries: list[ExposureIndustryOut]
    coverage: ExposureCoverageOut | None
    limits: list[str]


class ExposureBandOut(_Model):
    value: int
    boxes: list[list[float]]  # [west, south, east, north]


class ExposureAreaOut(_Model):
    value: float | None
    rings: list[list[list[float]]]


class ExposureMapOut(_Model):
    bands: list[ExposureBandOut]
    areas: list[ExposureAreaOut]


# -- helpers ---------------------------------------------------------------------------------------


def _service(session: AsyncSession, owner: User, clock: Clock) -> HoldingsService:
    return HoldingsService(session, owner.id, clock.now())


def _refused(exc: ValueError) -> ApiError:
    code = ErrorCode.RESOURCE_NOT_FOUND if isinstance(exc, NotFound) else ErrorCode.VALIDATION_ERROR
    return ApiError(code, str(exc))


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value.normalize(), "f")


def _collector(request: Request) -> Collector | None:
    found: Collector | None = getattr(request.app.state, "exposure_collector", None)
    return found


async def _ready(request: Request, service: HoldingsService) -> Collector:
    """A download may start only when the user has turned the feature on."""

    if not await service.enabled():
        raise ApiError(ErrorCode.CONFLICT, "Turn on physical exposure first.")
    collector = _collector(request)
    if collector is None:
        raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "This server does not collect exposure data.")
    return collector


def _request_out(request: UserRequest) -> ExposureRequestOut:
    return ExposureRequestOut(
        request_id=request.request_id,
        kind=request.kind,
        what=request.what,
        state=request.state,
        message=request.message,
        asked_at=request.asked_at,
    )


def _not_future(as_of: datetime | None, clock: Clock) -> None:
    if as_of is not None and as_of > clock.now():
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Choose a moment that has passed.")


# -- status and switch -----------------------------------------------------------------------------


@router.get("/status", response_model=ExposureStatusOut)
async def get_status(
    request: Request, owner: Owner, session: Session, clock: Now
) -> ExposureStatusOut:
    now = clock.now()
    collector = _collector(request)
    enabled = await _service(session, owner, clock).enabled()
    checks = {row.source_id: row for row in await session.scalars(select(SourceCheckRow))}
    names = {
        policy.EPA: "EPA facilities",
        policy.USGS: "USGS earthquakes",
        policy.NWS: "Weather alerts (NWS)",
        policy.NHC: "Storms (NHC)",
    }
    sources = []
    for source_id, name in names.items():
        check = checks.get(source_id)
        good = check.last_success_at if check else None
        late = good is None or now - good > policy.EVERY[source_id] * policy.STALE_INTERVALS
        sources.append(
            ExposureSourceOut(
                source_id=source_id,
                name=name,
                running=collector is not None and source_id in collector.running,
                last_attempt_at=check.last_attempt_at if check else None,
                last_success_at=good,
                last_error=check.last_error if check else None,
                stale=check is not None and late,
                zone_only_alerts=check.details.get("zone_only") if check else None,
            )
        )
    newest: dict[int, FacilitySnapshotRow] = {}
    for row in await session.scalars(
        select(FacilitySnapshotRow).order_by(FacilitySnapshotRow.observed_at)
    ):
        newest[row.reporting_year] = row
    return ExposureStatusOut(
        enabled=enabled,
        collecting=collector is not None,
        sources=sources,
        facility_years=[
            ExposureFacilityYearOut(year=year, sites=row.row_count, saved_at=row.observed_at)
            for year, row in sorted(newest.items(), reverse=True)
        ],
        requests=[_request_out(r) for r in collector.requests()] if collector else [],
        limits=list(report.GENERAL_LIMITS),
    )


@router.put("/enabled", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf])
async def set_enabled(
    body: ExposureSwitch, request: Request, owner: Owner, session: Session, clock: Now
) -> Response:
    await _service(session, owner, clock).switch(body.enabled)
    await session.commit()
    collector = _collector(request)
    if body.enabled and collector is not None:
        collector.wake()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/check-now", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf])
async def check_now(request: Request, owner: Owner, session: Session, clock: Now) -> Response:
    """Asks the earthquake, alert and storm feeds now. EPA's yearly list keeps its weekly check."""

    (await _ready(request, _service(session, owner, clock))).check_now()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/requests/earthquake", response_model=ExposureRequestOut, dependencies=[Csrf])
async def request_earthquake(
    body: ExposureQuakeRequest, request: Request, owner: Owner, session: Session, clock: Now
) -> ExposureRequestOut:
    """USGS sees which past earthquake was asked for; the page says so."""

    event_id = body.usgs_event_id.strip().lower()
    if not valid_event_id(event_id):
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "That is not a USGS event ID. Example: ci38457511."
        )
    collector = await _ready(request, _service(session, owner, clock))
    try:
        return _request_out(collector.ask("EARTHQUAKE", event_id))
    except TooManyRequests as exc:
        raise ApiError(ErrorCode.RATE_LIMITED, str(exc)) from None


@router.post("/requests/facility-year", response_model=ExposureRequestOut, dependencies=[Csrf])
async def request_facility_year(
    body: ExposureYearRequest, request: Request, owner: Owner, session: Session, clock: Now
) -> ExposureRequestOut:
    if body.year > clock.now().year:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "That year has not happened yet.")
    collector = await _ready(request, _service(session, owner, clock))
    try:
        return _request_out(collector.ask("FACILITY_YEAR", str(body.year)))
    except TooManyRequests as exc:
        raise ApiError(ErrorCode.RATE_LIMITED, str(exc)) from None


# -- holdings and matches --------------------------------------------------------------------------


@router.get("/holdings", response_model=ExposureHoldingsOut)
async def get_holdings(owner: Owner, session: Session, clock: Now) -> ExposureHoldingsOut:
    service = _service(session, owner, clock)
    rows = await service.holdings()
    matches: dict[uuid.UUID, list[ExposureMatchOut]] = {}
    for match in await service.matches([row.holding_id for row in rows]):
        matches.setdefault(match.holding_id, []).append(
            ExposureMatchOut(
                match_id=match.match_id,
                owner_name=match.owner_name,
                is_match=match.decision == "MATCH",
                basis=match.basis,
                valid_from=match.valid_from,
                valid_to=match.valid_to,
                confirmed_at=match.confirmed_at,
            )
        )
    return ExposureHoldingsOut(
        holdings=[
            ExposureHoldingOut(
                holding_id=row.holding_id,
                name=row.name,
                ticker=row.ticker,
                weight=_text(row.weight),
                added_at=row.added_at,
                matches=matches.get(row.holding_id, []),
            )
            for row in rows
        ]
    )


@router.post("/holdings", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf])
async def add_holding(
    body: ExposureHoldingAdd, owner: Owner, session: Session, clock: Now
) -> Response:
    try:
        await _service(session, owner, clock).add(body.name, body.ticker, body.weight)
    except HoldingError as exc:
        raise _refused(exc) from None
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/holdings/import", response_model=ExposureImportOut, dependencies=[Csrf])
async def import_holdings(
    body: ExposureHoldingsImport, owner: Owner, session: Session, clock: Now
) -> ExposureImportOut:
    """Check first (``apply`` false), then apply. Lines with a problem are never added."""

    try:
        lines = await _service(session, owner, clock).import_csv(body.content, apply=body.apply)
    except HoldingError as exc:
        raise _refused(exc) from None
    await session.commit()
    return ExposureImportOut(
        applied=body.apply,
        good=sum(line.problem is None for line in lines),
        lines=[
            ExposureImportLineOut(
                line=line.line,
                name=line.name,
                ticker=line.ticker,
                weight=_text(line.weight),
                problem=line.problem,
            )
            for line in lines
        ],
    )


@router.delete(
    "/holdings/{holding_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf]
)
async def remove_holding(
    holding_id: uuid.UUID, owner: Owner, session: Session, clock: Now
) -> Response:
    try:
        await _service(session, owner, clock).remove(holding_id)
    except HoldingError as exc:
        raise _refused(exc) from None
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _owner_out(owner: OwnerName, reason: MatchReason | None = None) -> ExposureOwnerOut:
    return ExposureOwnerOut(
        name=owner.name, sites=owner.facilities, newest_year=owner.newest_year, reason=reason
    )


@router.get("/holdings/{holding_id}/suggestions", response_model=ExposureOwnersOut)
async def get_suggestions(
    holding_id: uuid.UUID, owner: Owner, session: Session, clock: Now
) -> ExposureOwnersOut:
    try:
        found = await _service(session, owner, clock).suggestions(holding_id)
    except HoldingError as exc:
        raise _refused(exc) from None
    return ExposureOwnersOut(owners=[_owner_out(s.owner, s.reason) for s in found])


@router.post("/owners/search", response_model=ExposureOwnersOut, dependencies=[Csrf])
async def search_owners(
    body: ExposureOwnerSearch, owner: Owner, session: Session, clock: Now
) -> ExposureOwnersOut:
    """A POST although it changes nothing: the words typed must not be part of an address."""

    found = await _service(session, owner, clock).search(body.text)
    return ExposureOwnersOut(owners=[_owner_out(o) for o in found])


@router.post("/matches", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf])
async def decide_match(
    body: ExposureMatchDecision, owner: Owner, session: Session, clock: Now
) -> Response:
    try:
        await _service(session, owner, clock).decide(
            body.holding_id,
            body.owner_name,
            is_match=body.is_match,
            basis=body.basis,
            valid_from=body.valid_from,
            valid_to=body.valid_to,
        )
    except HoldingError as exc:
        raise _refused(exc) from None
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/matches/{match_id}/undo", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf]
)
async def undo_match(match_id: uuid.UUID, owner: Owner, session: Session, clock: Now) -> Response:
    try:
        await _service(session, owner, clock).undo(match_id)
    except HoldingError as exc:
        raise _refused(exc) from None
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- events ----------------------------------------------------------------------------------------


@router.get("/events", response_model=ExposureEventsOut)
async def get_events(
    owner: Owner,
    session: Session,
    clock: Now,
    as_of: AwareDatetime | None = None,
    kind: Kind | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> ExposureEventsOut:
    _not_future(as_of, clock)
    found = await list_events(
        session, owner.id, now=clock.now(), as_of=as_of, kind=kind, limit=limit
    )
    return ExposureEventsOut(
        events=[
            ExposureEventOut(
                event_id=item.event.event_id,
                kind=item.event.kind,  # type: ignore[arg-type]  # the table allows only these
                source_event_id=item.event.source_event_id,
                title=item.version.row.title,
                started_at=item.event.started_at,
                ends_at=item.version.row.ends_at,
                latitude=item.version.row.latitude,
                longitude=item.version.row.longitude,
                details=item.version.row.details,
                evidence=item.evidence,
                has_map=item.footprint is not None,
                sites=item.sites,
                holding_ids=list(item.holdings),
            )
            for item in found
        ]
    )


class ExposureViewQuery(_Model):
    as_of: AwareDatetime | None = None
    year: int | None = Field(default=None, ge=FIRST_YEAR, le=2100)
    footprint_id: uuid.UUID | None = None
    minimum: float | None = Field(default=None, ge=0, le=200, allow_inf_nan=False)
    holdings: Literal["current", "then"] = "current"


async def _view(
    session: AsyncSession, owner: User, clock: Clock, event_id: uuid.UUID, query: ExposureViewQuery
) -> ExposureView:
    _not_future(query.as_of, clock)
    try:
        view = await view_event(
            session,
            owner.id,
            event_id,
            now=clock.now(),
            as_of=query.as_of,
            year=query.year,
            footprint_id=query.footprint_id,
            minimum=query.minimum,
            holdings_then=query.holdings == "then",
        )
    except ViewError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from None
    if view is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "There is no such event at that moment.")
    return view


@router.get("/events/{event_id}", response_model=ExposureOut)
async def get_event(
    event_id: uuid.UUID,
    owner: Owner,
    session: Session,
    clock: Now,
    query: Annotated[ExposureViewQuery, Query()],
) -> ExposureOut:
    return _exposure_out(await _view(session, owner, clock, event_id, query))


@router.get("/events/{event_id}/report", response_class=Response)
async def get_report(
    event_id: uuid.UUID,
    owner: Owner,
    session: Session,
    clock: Now,
    query: Annotated[ExposureViewQuery, Query()],
) -> Response:
    """One self-contained page to keep or print."""

    view = await _view(session, owner, clock, event_id, query)
    return _file(report.report_html(view, now=clock.now()), "text/html", "exposure-report.html")


@router.get("/events/{event_id}/sites.csv", response_class=Response)
async def get_sites_csv(
    event_id: uuid.UUID,
    owner: Owner,
    session: Session,
    clock: Now,
    query: Annotated[ExposureViewQuery, Query()],
) -> Response:
    view = await _view(session, owner, clock, event_id, query)
    return _file(report.sites_csv(view), "text/csv", "exposure-sites.csv")


def _file(content: str, media_type: str, name: str) -> Response:
    return Response(
        content=content,
        media_type=f"{media_type}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/footprints/{footprint_id}/map", response_model=ExposureMapOut)
async def get_map(footprint_id: uuid.UUID, _owner: Owner, session: Session) -> ExposureMapOut:
    """The affected area for drawing. Thinned for the screen; no site's value comes from this."""

    if await session.get(FootprintRow, footprint_id) is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "There is no such map.")
    shape = shape_of(await load_shape(session, footprint_id))
    if isinstance(shape, IntensityGrid):
        bands = shape.bands(4)
        return ExposureMapOut(
            bands=[ExposureBandOut(value=v, boxes=b) for v, b in sorted(bands.items())], areas=[]
        )
    return ExposureMapOut(
        bands=[], areas=[ExposureAreaOut(value=a.value, rings=a.rings) for a in shape]
    )


def _exposure_out(view: ExposureView) -> ExposureOut:
    version, footprint, snapshot = view.version, view.footprint, view.snapshot
    return ExposureOut(
        event_id=view.event.event_id,
        kind=view.event.kind,  # type: ignore[arg-type]  # the table allows only these
        source_event_id=view.event.source_event_id,
        title=version.row.title,
        started_at=view.event.started_at,
        ends_at=version.row.ends_at,
        latitude=version.row.latitude,
        longitude=version.row.longitude,
        details=version.row.details,
        as_of=view.as_of,
        evidence=view.evidence,
        event_record=ExposureRecordOut(
            evidence=version.evidence,
            source_updated_at=version.row.source_updated_at,
            observed_at=version.row.observed_at,
        ),
        footprint_record=ExposureRecordOut(
            evidence=footprint.evidence,
            source_updated_at=footprint.row.source_updated_at,
            observed_at=footprint.row.observed_at,
        )
        if footprint
        else None,
        facility_record=ExposureRecordOut(
            evidence=snapshot.evidence, source_updated_at=None, observed_at=snapshot.row.observed_at
        )
        if snapshot
        else None,
        facility_year=snapshot.row.reporting_year if snapshot else None,
        years=[ExposureYearOut(year=year, available=available) for year, available in view.years],
        footprints=[
            ExposureFootprintOut(
                footprint_id=row.footprint_id,
                product_id=row.product_id,
                product_version=row.product_version,
                review_status=row.review_status,
                source_updated_at=row.source_updated_at,
                observed_at=row.observed_at,
                evidence=evidence,
                skipped_reason=row.skipped_reason,
                used=footprint is not None and row.footprint_id == footprint.row.footprint_id,
            )
            for row, evidence in view.footprints
        ],
        minimum=view.minimum,
        sites=[
            ExposureSiteOut(
                facility_id=hit.site.facility_id,
                name=hit.site.name,
                city=hit.site.city,
                state=hit.site.state,
                latitude=hit.site.latitude or 0,
                longitude=hit.site.longitude or 0,
                industry_code=industry(hit.site.naics_code)[0],
                industry=industry(hit.site.naics_code)[1],
                value=hit.value,
                owners=[
                    ExposureOwnerShareOut(name=o.name, share=_text(o.share))
                    for o in hit.site.owners
                ],
                owner_note=hit.site.owner_note,
                holding_ids=list(hit.holdings),
            )
            for hit in view.hits
        ],
        holdings=[
            ExposureHoldingHitOut(
                holding_id=h.holding.holding_id,
                name=h.holding.name,
                ticker=h.holding.ticker,
                weight=_text(h.holding.weight),
                sites=h.sites,
                highest=h.highest,
                known_later=h.known_later,
            )
            for h in view.holdings
        ],
        unmatched_owners=[ExposureUnmatchedOut(name=o.name, sites=o.sites) for o in view.unmatched],
        industries=[
            ExposureIndustryOut(code=code, name=name, sites=count)
            for code, name, count in industries_of(view.hits)
        ],
        coverage=ExposureCoverageOut(**vars(view.coverage)) if view.coverage else None,
        limits=report.limits(view.event.kind),
    )
