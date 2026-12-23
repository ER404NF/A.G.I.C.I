"""News, read only (M9.36). Owner-only.

Served: the feed (newest first, keyset-paginated), one item with its revisions, and the configured
sources with their health. Not served yet, because the pipeline that would fill them is not built:
events, scheduled events, per-instrument events, instrument links and event classification
on an item.

Two rules shape every answer:

* ``first_observed_at`` is the availability time (M9.14). ``as_of`` keeps only items we had seen by
  then, so a point-in-time read cannot see an item first observed later, and an item shows the
  publisher's claimed time and our first sight of it as two different fields.
* the feed is paginated by cursor, never by offset, so a feed that gains items while you read it
  neither repeats nor skips one. The spec's cursor is ``(first_observed_at, news_id)``; items
  fetched in one poll share a ``first_observed_at``, so the sort key adds the publisher's time
  between the two (``first_observed_at, coalesce(published_at, first_observed_at), news_id``), which
  keeps the keyset property and puts a batch in publication order rather than in id order.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, and_, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.news_storage import shrink_days
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_owner
from trading_platform.core.clock import Clock
from trading_platform.core.config import get_settings
from trading_platform.db.models.user import User
from trading_platform.instruments.models import Venue
from trading_platform.news.compact import display_summary
from trading_platform.news.event_queries import (
    Entity,
    entities_for,
    instrument_ids_for,
    linked,
    linked_through_issuer_of,
    linked_to_venue,
)
from trading_platform.news.ingestion import OUT_OF_ORDER
from trading_platform.news.latency import (
    OBSERVE_TO_PERSIST_P95_TARGET_SECONDS,
    Leg,
    SourceLatency,
    source_latency,
    unmeasured_legs,
)
from trading_platform.news.models import (
    EventEntityLink,
    MarketEvent,
    NewsItem,
    NewsRevision,
    NewsSource,
)
from trading_platform.news.registry import NewsConfig, load_news_config
from trading_platform.news.search import ESCAPE, contains_pattern
from trading_platform.news.status import feed_statuses
from trading_platform.news.taxonomy import EVENT_TYPES
from trading_platform.watchlists.models import Watchlist, WatchlistItem

router = APIRouter(prefix="/news", tags=["news"])

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
CORRECTION_STATUSES = ("UPDATED", "CORRECTED", "RETRACTED", "DELETED_AT_SOURCE")
CONFIG_NAME = "news_sources.yaml"


def get_news_config() -> NewsConfig:
    """The source registry file. A dependency so tests (and another deployment) can replace it."""

    path = Path(get_settings().data.source_config).parent / CONFIG_NAME
    try:
        return load_news_config(path)
    except ValueError as exc:
        raise ApiError(
            ErrorCode.SERVICE_UNAVAILABLE, f"The news source registry cannot be read: {exc}"
        ) from exc


# -- output models --------------------------------------------------------------------------------
class LinkedEntityOut(BaseModel):
    """A company or instrument the item's event is tied to (M9.26: "linked instruments")."""

    model_config = ConfigDict(extra="forbid")

    entity_type: str
    name: str
    issuer_id: uuid.UUID | None
    instrument_id: uuid.UUID | None
    method: str


class NewsItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    news_id: uuid.UUID
    source_id: str
    source_name: str
    authority_class: str
    is_official: bool
    title: str
    summary: str | None
    # what the News table shows: the same text, or a two-line version of an old article when the
    # owner's storage setting asks for it (``summary`` itself is never shortened)
    display_summary: str | None = None
    summary_shortened: bool = False
    language: str | None
    canonical_url: str | None
    # the publisher's claim, with how far it can be trusted (M9.13)
    published_at: UtcDatetime | None
    published_at_original: str | None
    published_at_confidence: str | None
    source_updated_at: UtcDatetime | None
    # when WE saw it: the availability time (M9.14)
    first_observed_at: UtcDatetime
    last_observed_at: UtcDatetime
    availability: Literal["LIVE"] = "LIVE"
    status: str
    current_revision: int
    flags: list[str]
    # the type of the event this item is the primary source of, when it is one (M9.20)
    event_type: str | None = None
    # the companies and instruments that event is tied to, as known at the moment asked about
    entities: list[LinkedEntityOut] = []


class NewsListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[NewsItemOut]
    next_cursor: str | None
    as_of: UtcDatetime | None


class RevisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_number: int
    observed_at: UtcDatetime
    title: str
    summary: str | None
    content_hash: str
    source_updated_at: UtcDatetime | None
    # the item's status as of this version, who recorded it (the feed or a person) and, for a
    # person, why (M9.18)
    status: str
    basis: str
    note: str | None


class NewsDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: NewsItemOut
    revisions: list[RevisionOut]
    copyright_policy: str
    as_of: UtcDatetime | None = None
    note: str = (
        "Every revision is kept. The original claim and when we first saw it stay on record "
        "after a correction."
    )


class FeedHealthOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    poll_interval_seconds: int
    health: str
    reason: str
    last_success_at: UtcDatetime | None
    last_new_item_at: UtcDatetime | None
    consecutive_failures: int
    circuit_open_until: UtcDatetime | None
    items_last_24h: int
    failures_last_24h: int


class SourceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    display_name: str
    authority_class: str
    is_official: bool
    copyright_policy: str
    enabled: bool
    feeds: list[FeedHealthOut]


class LegOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int
    p50_seconds: float | None
    p90_seconds: float | None
    p95_seconds: float | None
    max_seconds: float | None


class SourceLatencyOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_name: str
    items: int
    # the publisher's own time to our first sight of the item: outside this app's control (M9.39)
    publish_to_first_observed: LegOut
    # our first sight to the database row being written
    observe_to_persist: LegOut
    # items the publisher stamped later than we saw them: counted here, never as negative latency
    publisher_clock_ahead: int
    # items first seen in the feed's first successful read: the feed's history, not a delay, so
    # they are left out of the publisher leg
    backlog_items: int


class LatencyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_from: UtcDatetime
    window_to: UtcDatetime
    sources: list[SourceLatencyOut]
    # M9.39 "persisted to WebSocket": how long new events waited between being written and being
    # handed to the open sockets, since this API process started. Empty when live delivery is off.
    live_delivery: LegOut | None
    # the legs of M9.39 this app cannot measure, said instead of being reported as zero
    unmeasured: list[str]
    observe_to_persist_p95_target_seconds: float
    note: str = (
        "Publisher time to first sight includes the feed's own delay and our polling interval, "
        "which this app does not control, and an item imported in bulk looks late by the length "
        "of the gap. Only publisher times with a known zone are counted."
    )


class SourceListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[SourceOut]


# -- helpers --------------------------------------------------------------------------------------
def _official(authority_class: str) -> bool:
    return authority_class.startswith("PRIMARY_")


# A flag that only exists because of something seen later; it cannot be part of a past view.
_LATER_FLAGS = frozenset({OUT_OF_ORDER})


def to_item_out(
    row: NewsItem,
    source_name: str,
    known: NewsRevision | None = None,
    event_type: str | None = None,
    entities: Sequence[Entity] = (),
) -> NewsItemOut:
    """The item as served. With ``known`` (the latest version observed by a past moment) everything
    that changes over time comes from that version, never from the item's present state, so a view
    "as of" a moment cannot show a headline, status or sighting that came after it (M9.14)."""

    if known is None:
        text = (row.title, row.summary, row.source_updated_at)
        status, revision, last_seen, flags = row.status, row.current_revision, None, row.flags
    else:
        text = (known.title, known.summary, known.source_updated_at)
        status, revision = known.status, known.revision_number
        last_seen = known.observed_at
        flags = [flag for flag in row.flags if flag not in _LATER_FLAGS]
    return NewsItemOut(
        news_id=row.news_id,
        source_id=row.source_id,
        source_name=source_name,
        authority_class=row.authority_class,
        is_official=_official(row.authority_class),
        title=text[0],
        summary=text[1],
        language=row.language,
        canonical_url=row.canonical_url,
        published_at=row.published_at,
        published_at_original=row.published_at_original,
        published_at_confidence=row.published_at_confidence,
        source_updated_at=text[2],
        first_observed_at=row.first_observed_at,
        last_observed_at=last_seen or row.last_observed_at,
        status=status,
        current_revision=revision,
        event_type=event_type,
        entities=[
            LinkedEntityOut(
                entity_type=e.entity_type,
                name=e.name,
                issuer_id=e.issuer_id,
                instrument_id=e.instrument_id,
                method=e.method,
            )
            for e in entities
        ],
        flags=list(flags),
    )


def _tied_to(instrument_ids: set[uuid.UUID], as_of: datetime | None) -> ColumnElement[bool]:
    """The item's event is about one of these instruments, or about an issuer that issued one on
    the day: the same ties the instrument page uses."""

    return or_(
        linked(EventEntityLink.instrument_id, instrument_ids, as_of),
        linked_through_issuer_of(instrument_ids, as_of),
    )


def encode_cursor(observed: datetime, sort_key: datetime, news_id: uuid.UUID) -> str:
    payload = json.dumps(
        [observed.astimezone(UTC).isoformat(), sort_key.astimezone(UTC).isoformat(), str(news_id)]
    )
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        observed, sort_key, news_id = json.loads(base64.urlsafe_b64decode(padded))
        return (
            datetime.fromisoformat(observed),
            datetime.fromisoformat(sort_key),
            uuid.UUID(news_id),
        )
    except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as exc:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "`cursor` is not a cursor this API issued."
        ) from exc


# -- routes ---------------------------------------------------------------------------------------
def _leg_out(leg: Leg) -> LegOut:
    return LegOut(
        count=leg.count,
        p50_seconds=leg.p50_seconds,
        p90_seconds=leg.p90_seconds,
        p95_seconds=leg.p95_seconds,
        max_seconds=leg.max_seconds,
    )


def _latency_out(row: SourceLatency) -> SourceLatencyOut:
    return SourceLatencyOut(
        source_id=row.source_id,
        source_name=row.source_name,
        items=row.items,
        publish_to_first_observed=_leg_out(row.publish_to_first_observed),
        observe_to_persist=_leg_out(row.observe_to_persist),
        publisher_clock_ahead=row.publisher_clock_ahead,
        backlog_items=row.backlog,
    )


@router.get("/latency", response_model=LatencyResponse)
async def get_latency(
    request: Request,
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    hours: Annotated[int, Query(ge=1, le=24 * 90)] = 24 * 7,
) -> LatencyResponse:
    """How late each source's items reach this app, over those first seen in the last ``hours``."""

    end = clock.now()
    start = end - timedelta(hours=hours)
    rows = await source_latency(session, start, end)
    live = getattr(request.app.state, "live_event_stats", None)
    delivery = live.snapshot() if live is not None else None
    return LatencyResponse(
        window_from=start,
        window_to=end,
        sources=[_latency_out(r) for r in rows],
        live_delivery=(
            LegOut(
                count=delivery.count,
                p50_seconds=delivery.p50_seconds,
                p90_seconds=delivery.p90_seconds,
                p95_seconds=delivery.p95_seconds,
                max_seconds=delivery.max_seconds,
            )
            if delivery is not None
            else None
        ),
        unmeasured=list(unmeasured_legs(live is not None)),
        observe_to_persist_p95_target_seconds=OBSERVE_TO_PERSIST_P95_TARGET_SECONDS,
    )


@router.get("/sources", response_model=SourceListResponse)
async def list_sources(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    config: Annotated[NewsConfig, Depends(get_news_config)],
) -> SourceListResponse:
    """The configured sources and, for each feed, its health (M9.38)."""

    statuses = await feed_statuses(session, config, clock.now())
    by_feed = {(s.source_id, s.feed_url): s for s in statuses}
    stored = {s.source_id: s for s in (await session.execute(select(NewsSource))).scalars()}
    out: list[SourceOut] = []
    for source in config.sources:
        row = stored.get(source.source_id)
        feeds = []
        for feed in source.feeds:
            status = by_feed[(source.source_id, feed.url)]
            feeds.append(
                FeedHealthOut(
                    url=feed.url,
                    poll_interval_seconds=feed.poll_interval_seconds,
                    health=status.health.state.value,
                    reason=status.health.reason,
                    last_success_at=status.state.last_success_at,
                    last_new_item_at=status.state.last_new_item_at,
                    consecutive_failures=status.state.consecutive_failures,
                    circuit_open_until=status.state.circuit_open_until,
                    items_last_24h=status.items_last_24h,
                    failures_last_24h=status.failures_last_24h,
                )
            )
        out.append(
            SourceOut(
                source_id=source.source_id,
                display_name=source.display_name,
                authority_class=source.authority_class,
                is_official=_official(source.authority_class),
                copyright_policy=source.copyright_policy,
                enabled=source.enabled and (row is None or row.enabled),
                feeds=feeds,
            )
        )
    return SourceListResponse(sources=out)


@router.get("", response_model=NewsListResponse)
async def list_news(
    owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    source_id: Annotated[str | None, Query(max_length=64)] = None,
    official_only: bool = False,
    q: Annotated[str | None, Query(max_length=200)] = None,
    language: Annotated[str | None, Query(max_length=16)] = None,
    corrections_only: bool = False,
    instrument_id: uuid.UUID | None = None,
    watchlist_id: uuid.UUID | None = None,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
    market: Annotated[str | None, Query(pattern="^[A-Za-z0-9]{4}$")] = None,
    country: Annotated[str | None, Query(pattern="^[A-Za-z]{2}$")] = None,
    observed_from: datetime | None = None,
    observed_to: datetime | None = None,
    as_of: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> NewsListResponse:
    for name, value in (
        ("observed_from", observed_from),
        ("observed_to", observed_to),
        ("as_of", as_of),
    ):
        if value is not None and value.tzinfo is None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, f"`{name}` must include a time zone.")
    if observed_from and observed_to and observed_from > observed_to:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "`observed_from` must not be after `observed_to`."
        )

    sort_key = func.coalesce(NewsItem.published_at, NewsItem.first_observed_at)
    # the event an item is the primary source of: an event first public after ``as_of`` is not there
    event_visible = [MarketEvent.primary_source_news_id == NewsItem.news_id]
    if as_of is not None:
        event_visible.append(MarketEvent.first_public_observed_at <= as_of)
    statement = (
        select(NewsItem, NewsSource.display_name, MarketEvent.event_type, MarketEvent.event_id)
        .join(NewsSource, NewsSource.source_id == NewsItem.source_id)
        .outerjoin(MarketEvent, and_(*event_visible))
    )
    title_column, status_column = NewsItem.title, NewsItem.status
    if as_of is not None:
        # the version each item had at that moment: the latest one observed by then. The headline,
        # the status and the search all read it, so a correction made later is invisible (M9.14).
        latest = (
            select(func.max(NewsRevision.revision_number))
            .where(NewsRevision.news_id == NewsItem.news_id, NewsRevision.observed_at <= as_of)
            .correlate(NewsItem)
            .scalar_subquery()
        )
        statement = statement.add_columns(NewsRevision).join(
            NewsRevision,
            and_(NewsRevision.news_id == NewsItem.news_id, NewsRevision.revision_number == latest),
        )
        title_column, status_column = NewsRevision.title, NewsRevision.status
    conditions = []
    if source_id:
        conditions.append(NewsItem.source_id == source_id)
    if official_only:
        conditions.append(NewsItem.authority_class.like("PRIMARY\\_%", escape="\\"))
    if q and q.strip():
        conditions.append(title_column.ilike(contains_pattern(q.strip()), escape=ESCAPE))
    if language:
        conditions.append(NewsItem.language == language)
    if corrections_only:
        conditions.append(status_column.in_(CORRECTION_STATUSES))
    if observed_from:
        conditions.append(NewsItem.first_observed_at >= observed_from)
    if observed_to:
        conditions.append(NewsItem.first_observed_at <= observed_to)
    # the filters that go through the event an item is the primary source of: an item that is not
    # one has no company, instrument or market, so it is not in any of these views (M9.26)
    if event_type is not None:
        if event_type not in EVENT_TYPES:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "`event_type` is not an event type.")
        conditions.append(MarketEvent.event_type == event_type)
    if instrument_id is not None:
        found = await instrument_ids_for(session, instrument_id)
        if found is None:
            raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.")
        conditions.append(_tied_to(found[2], as_of))
    if watchlist_id is not None:
        watchlist = await session.get(Watchlist, watchlist_id)
        if watchlist is None or watchlist.owner_user_id != owner.id:
            raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Watchlist not found.")
        members = (
            (
                await session.execute(
                    select(WatchlistItem.instrument_id).where(
                        WatchlistItem.watchlist_id == watchlist_id
                    )
                )
            )
            .scalars()
            .all()
        )
        every: set[uuid.UUID] = set()
        for member in members:
            ids = await instrument_ids_for(session, member)
            if ids is not None:
                every |= ids[2]
        conditions.append(_tied_to(every, as_of) if every else false())
    if market is not None:
        conditions.append(linked_to_venue(Venue.mic == market.upper(), as_of))
    if country is not None:
        conditions.append(linked_to_venue(Venue.country_code == country.upper(), as_of))
    if as_of is not None:
        # point in time: only what we had seen by then (M9.14). An item observed later is not here.
        conditions.append(NewsItem.first_observed_at <= as_of)
    if cursor:
        observed, key, news_id = decode_cursor(cursor)
        conditions.append(
            or_(
                NewsItem.first_observed_at < observed,
                and_(
                    NewsItem.first_observed_at == observed,
                    or_(
                        sort_key < key,
                        and_(sort_key == key, NewsItem.news_id < news_id),
                    ),
                ),
            )
        )
    rows = (
        await session.execute(
            statement.where(*conditions)
            .order_by(NewsItem.first_observed_at.desc(), sort_key.desc(), NewsItem.news_id.desc())
            .limit(limit + 1)
        )
    ).all()
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit and page:
        last = page[-1][0]
        next_cursor = encode_cursor(
            last.first_observed_at, last.published_at or last.first_observed_at, last.news_id
        )
    entities = await entities_for(session, {row[3] for row in page if row[3] is not None}, as_of)
    items = [
        to_item_out(
            row[0],
            row[1],
            row[4] if as_of is not None else None,
            row[2],
            entities.get(row[3], []) if row[3] is not None else [],
        )
        for row in page
    ]
    days = await shrink_days(session, owner.id)
    now = clock.now()
    for item, row in zip(items, page, strict=True):
        seen = row[0].published_at or row[0].first_observed_at
        item.display_summary, item.summary_shortened = display_summary(
            item.summary, seen, now, days
        )
    return NewsListResponse(
        items=items,
        next_cursor=next_cursor,
        as_of=as_of,
    )


@router.get("/{news_id}", response_model=NewsDetailResponse)
async def get_news(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    news_id: uuid.UUID,
    as_of: datetime | None = None,
) -> NewsDetailResponse:
    if as_of is not None and as_of.tzinfo is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`as_of` must include a time zone.")
    row = (
        await session.execute(
            select(NewsItem, NewsSource)
            .join(NewsSource, NewsSource.source_id == NewsItem.source_id)
            .where(NewsItem.news_id == news_id)
        )
    ).first()
    if row is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "News item not found.")
    item, source = row
    conditions = [NewsRevision.news_id == news_id]
    if as_of is not None:
        conditions.append(NewsRevision.observed_at <= as_of)
    revisions = (
        (
            await session.execute(
                select(NewsRevision).where(*conditions).order_by(NewsRevision.revision_number)
            )
        )
        .scalars()
        .all()
    )
    if as_of is not None and not revisions:
        # first seen after that moment: it does not exist in a view of that moment
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "News item not found.")
    event_conditions = [MarketEvent.primary_source_news_id == news_id]
    if as_of is not None:
        event_conditions.append(MarketEvent.first_public_observed_at <= as_of)
    event = (
        await session.execute(
            select(MarketEvent.event_type, MarketEvent.event_id).where(*event_conditions)
        )
    ).first()
    event_type = event[0] if event is not None else None
    entities = await entities_for(session, [event[1]] if event is not None else [], as_of)
    return NewsDetailResponse(
        item=to_item_out(
            item,
            source.display_name,
            revisions[-1] if as_of is not None else None,
            event_type,
            entities[event[1]] if event is not None else [],
        ),
        revisions=[
            RevisionOut(
                revision_number=r.revision_number,
                observed_at=r.observed_at,
                title=r.title,
                summary=r.summary,
                content_hash=r.content_hash,
                source_updated_at=r.source_updated_at,
                status=r.status,
                basis=r.basis,
                note=r.note,
            )
            for r in revisions
        ],
        copyright_policy=source.copyright_policy,
        as_of=as_of,
    )
