"""Events, read only (M9.36). Owner-only.

Served: the event feed, one event with the companies it is about, the items it rests on, and an
instrument's events. An event is the real-world thing; the items are what was published about it
(M9.10). Today only SEC filings create events (M9.5).

Point in time (M9.14): ``as_of`` alone means "what was knowable then". An event first public after
that moment is not there; an item is shown as the version that existed then; and a link to a company
is shown only if it existed then (see ``news/event_queries.py`` for which links are as old as the
event). The feed is paginated by cursor, never by offset.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.news import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    NewsItemOut,
    decode_cursor,
    encode_cursor,
    to_item_out,
)
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.news.event_queries import (
    EventView,
    event_sources,
    fill,
    instrument_ids_for,
    linked,
    linked_through_issuer_of,
)
from trading_platform.news.models import EventEntityLink, MarketEvent, NewsSource
from trading_platform.news.taxonomy import EventType

router = APIRouter(tags=["events"])


class EntityOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["ISSUER", "INSTRUMENT"]
    issuer_id: uuid.UUID | None
    instrument_id: uuid.UUID | None
    name: str
    # how we know (M9.19): the rung of the ladder, and what was matched
    method: str
    matched_value: str | None


class EventOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID
    event_type: str
    event_time: UtcDatetime | None
    # when the system first knew of the event: the time research uses (M9.14)
    first_public_observed_at: UtcDatetime
    confidence: str
    status: str
    headline: str | None
    # who published the primary item and where it lives (a plain http(s) address or none)
    source_name: str | None
    source_url: str | None
    # whether the primary item was later updated, corrected or retracted, as of the view
    source_status: str | None
    primary_source_news_id: uuid.UUID | None
    # how the type was decided: the rule, and the taxonomy version it belongs to (M9.20)
    classification_rule: str | None
    taxonomy_version: str | None
    source_count: int
    entities: list[EntityOut]
    # in an instrument's list only: linked to the instrument itself, or to its issuer
    scope: Literal["INSTRUMENT", "ISSUER"] | None = None


class EventListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[EventOut]
    next_cursor: str | None
    as_of: UtcDatetime | None


class InstrumentEventsResponse(EventListResponse):
    instrument_id: uuid.UUID
    redirected_from: uuid.UUID | None


class EventSourceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_primary: bool
    item: NewsItemOut


class EventSourcesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID
    sources: list[EventSourceOut]
    as_of: UtcDatetime | None
    note: str = (
        "An event is not an article: these are the items published about it. Several items from "
        "one outlet or a syndicated copy are not independent confirmation."
    )


class EventDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: EventOut
    as_of: UtcDatetime | None


def _out(view: EventView) -> EventOut:
    event = view.event
    return EventOut(
        event_id=event.event_id,
        event_type=event.event_type,
        event_time=event.event_time,
        first_public_observed_at=event.first_public_observed_at,
        confidence=event.confidence,
        status=event.status,
        headline=view.headline,
        source_name=view.source_name,
        source_url=view.source_url,
        source_status=view.source_status,
        primary_source_news_id=event.primary_source_news_id,
        classification_rule=event.classification_rule,
        taxonomy_version=event.taxonomy_version,
        source_count=view.source_count,
        entities=[
            EntityOut(
                entity_type=e.entity_type,  # type: ignore[arg-type]
                issuer_id=e.issuer_id,
                instrument_id=e.instrument_id,
                name=e.name,
                method=e.method,
                matched_value=e.matched_value,
            )
            for e in view.entities
        ],
        scope=view.scope,  # type: ignore[arg-type]
    )


def _require_zone(**values: datetime | None) -> None:
    for name, value in values.items():
        if value is not None and value.tzinfo is None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, f"`{name}` must include a time zone.")


async def _page(
    session: AsyncSession,
    conditions: list,  # type: ignore[type-arg]
    *,
    limit: int,
    cursor: str | None,
    as_of: datetime | None,
    observed_from: datetime | None,
    observed_to: datetime | None,
    instrument_ids: set[uuid.UUID] | None = None,
) -> tuple[list[EventView], str | None]:
    sort_key = func.coalesce(MarketEvent.event_time, MarketEvent.first_public_observed_at)
    if observed_from:
        conditions.append(MarketEvent.first_public_observed_at >= observed_from)
    if observed_to:
        conditions.append(MarketEvent.first_public_observed_at <= observed_to)
    if as_of is not None:
        conditions.append(MarketEvent.first_public_observed_at <= as_of)
    if cursor:
        observed, key, event_id = decode_cursor(cursor)
        conditions.append(
            or_(
                MarketEvent.first_public_observed_at < observed,
                and_(
                    MarketEvent.first_public_observed_at == observed,
                    or_(sort_key < key, and_(sort_key == key, MarketEvent.event_id < event_id)),
                ),
            )
        )
    rows = (
        (
            await session.execute(
                select(MarketEvent)
                .where(*conditions)
                .order_by(
                    MarketEvent.first_public_observed_at.desc(),
                    sort_key.desc(),
                    MarketEvent.event_id.desc(),
                )
                .limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    page = list(rows[:limit])
    next_cursor = None
    if len(rows) > limit and page:
        last = page[-1]
        next_cursor = encode_cursor(
            last.first_public_observed_at,
            last.event_time or last.first_public_observed_at,
            last.event_id,
        )
    return await fill(session, page, as_of, instrument_ids=instrument_ids or ()), next_cursor


@router.get("/events", response_model=EventListResponse)
async def list_events(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    event_type: EventType | None = None,
    issuer_id: uuid.UUID | None = None,
    instrument_id: uuid.UUID | None = None,
    observed_from: datetime | None = None,
    observed_to: datetime | None = None,
    as_of: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> EventListResponse:
    _require_zone(observed_from=observed_from, observed_to=observed_to, as_of=as_of)
    if observed_from and observed_to and observed_from > observed_to:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "`observed_from` must not be after `observed_to`."
        )
    conditions: list = []  # type: ignore[type-arg]
    if event_type:
        conditions.append(MarketEvent.event_type == event_type.value)
    if issuer_id is not None:
        conditions.append(linked(EventEntityLink.issuer_id, {issuer_id}, as_of))
    if instrument_id is not None:
        conditions.append(linked(EventEntityLink.instrument_id, {instrument_id}, as_of))
    views, next_cursor = await _page(
        session,
        conditions,
        limit=limit,
        cursor=cursor,
        as_of=as_of,
        observed_from=observed_from,
        observed_to=observed_to,
    )
    return EventListResponse(events=[_out(v) for v in views], next_cursor=next_cursor, as_of=as_of)


async def _event_or_404(
    session: AsyncSession, event_id: uuid.UUID, as_of: datetime | None
) -> MarketEvent:
    event = await session.get(MarketEvent, event_id)
    if event is None or (as_of is not None and event.first_public_observed_at > as_of):
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Event not found.")
    return event


@router.get("/events/{event_id}", response_model=EventDetailResponse)
async def get_event(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    event_id: uuid.UUID,
    as_of: datetime | None = None,
) -> EventDetailResponse:
    _require_zone(as_of=as_of)
    event = await _event_or_404(session, event_id, as_of)
    (view,) = await fill(session, [event], as_of)
    return EventDetailResponse(event=_out(view), as_of=as_of)


@router.get("/events/{event_id}/sources", response_model=EventSourcesResponse)
async def get_event_sources(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    event_id: uuid.UUID,
    as_of: datetime | None = None,
) -> EventSourcesResponse:
    _require_zone(as_of=as_of)
    event = await _event_or_404(session, event_id, as_of)
    views = await event_sources(session, event, as_of)
    names = {
        s.source_id: s.display_name
        for s in (await session.execute(select(NewsSource))).scalars().all()
    }
    return EventSourcesResponse(
        event_id=event_id,
        sources=[
            EventSourceOut(
                is_primary=v.is_primary,
                item=to_item_out(v.item, names.get(v.item.source_id, v.item.source_id), v.known),
            )
            for v in views
        ],
        as_of=as_of,
    )


@router.get("/instruments/{instrument_id}/events", response_model=InstrumentEventsResponse)
async def list_instrument_events(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    instrument_id: uuid.UUID,
    event_type: EventType | None = None,
    observed_from: datetime | None = None,
    observed_to: datetime | None = None,
    as_of: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> InstrumentEventsResponse:
    """Events linked to the instrument, and events about an issuer that issued it on the day."""

    _require_zone(observed_from=observed_from, observed_to=observed_to, as_of=as_of)
    if observed_from and observed_to and observed_from > observed_to:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "`observed_from` must not be after `observed_to`."
        )
    resolved = await instrument_ids_for(session, instrument_id)
    if resolved is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.")
    canonical, redirected_from, ids = resolved
    conditions: list = [  # type: ignore[type-arg]
        or_(
            linked(EventEntityLink.instrument_id, ids, as_of),
            linked_through_issuer_of(ids, as_of),
        )
    ]
    if event_type:
        conditions.append(MarketEvent.event_type == event_type.value)
    views, next_cursor = await _page(
        session,
        conditions,
        limit=limit,
        cursor=cursor,
        as_of=as_of,
        observed_from=observed_from,
        observed_to=observed_to,
        instrument_ids=ids,
    )
    return InstrumentEventsResponse(
        instrument_id=canonical,
        redirected_from=redirected_from,
        events=[_out(v) for v in views],
        next_cursor=next_cursor,
        as_of=as_of,
    )
