"""Reading events, and what is knowable about them at a moment (M9.14, M9.19, M9.36).

Three things become knowable at three different moments, and a past view keeps all three apart:

* the EVENT, at ``first_public_observed_at``
* each ITEM about it, at the item's own ``first_observed_at`` (and the version of it that existed by
  then, never a later correction)
* each LINK to a company or instrument. A link made by an exact rule from data the event carried
  (the source's own identifier, our issuer registry on the day) is as old as the event. A link a
  person or a text matcher made is as old as the row, so a link added later never rewrites what was
  known earlier.

Nothing here writes.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import (
    ColumnElement,
    ColumnExpressionArgument,
    Date,
    and_,
    case,
    exists,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from trading_platform.instruments.enums import RelationshipType
from trading_platform.instruments.models import (
    Instrument,
    InstrumentRedirect,
    Issuer,
    IssuerInstrumentLink,
    Venue,
)
from trading_platform.news.models import (
    EventEntityLink,
    MarketEvent,
    MarketEventNews,
    NewsItem,
    NewsRevision,
    NewsSource,
)
from trading_platform.news.taxonomy import LinkMethod

# links an exact rule made from what the event itself carried, with the registry as it stood: as
# old as the event. A link found by reading the event's TEXT against a registry (an alias, a
# qualified symbol) is NOT here: the registry may have learned the name after the event, so such a
# link is as old as its own row (ADR-0040).
EXACT_METHODS = (
    LinkMethod.EXPLICIT_SOURCE_ID.value,
    LinkMethod.CANONICAL_REGISTRY.value,
)


def link_available_at() -> ColumnElement[datetime]:
    return case(
        (EventEntityLink.method.in_(EXACT_METHODS), MarketEvent.first_public_observed_at),
        else_=EventEntityLink.created_at,
    )


def _link_visible(as_of: datetime | None) -> ColumnElement[bool]:
    """A link is visible from when it existed until it was retracted. Now, that is every link that
    has not been retracted; at a past moment, also one that was retracted later (the view is of what
    was believed then)."""

    if as_of is None:
        return EventEntityLink.retracted_at.is_(None)
    return and_(
        link_available_at() <= as_of,
        or_(EventEntityLink.retracted_at.is_(None), EventEntityLink.retracted_at > as_of),
    )


def event_day() -> ColumnElement[date]:
    """The UTC calendar day an event happened (or, with no time, was first seen)."""

    return func.timezone(
        "UTC", func.coalesce(MarketEvent.event_time, MarketEvent.first_public_observed_at)
    ).cast(Date)


@dataclass(frozen=True)
class Entity:
    entity_type: str
    issuer_id: uuid.UUID | None
    instrument_id: uuid.UUID | None
    name: str
    method: str
    matched_value: str | None


@dataclass
class EventView:
    event: MarketEvent
    headline: str | None = None
    source_name: str | None = None  # who published the primary item
    # the primary item's status as it stood by the moment asked about: ACTIVE, UPDATED, CORRECTED,
    # RETRACTED or DELETED_AT_SOURCE (M9.25 shows a correction status beside an event)
    source_status: str | None = None
    source_url: str | None = None  # where the primary item lives
    source_count: int = 0
    entities: list[Entity] = field(default_factory=list)
    scope: str | None = None  # for an instrument's list: linked to it, or to its issuer


@dataclass(frozen=True)
class SourceView:
    item: NewsItem
    known: NewsRevision  # the version that existed at the moment asked about
    is_primary: bool


async def instrument_ids_for(
    session: AsyncSession, instrument_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID | None, set[uuid.UUID]] | None:
    """The canonical instrument, the id it was reached by if that was a retired one, and every id
    that now means it (a merged instrument keeps its old events). None if there is no such
    instrument."""

    redirect = await session.get(InstrumentRedirect, instrument_id)
    canonical = redirect.new_instrument_id if redirect is not None else instrument_id
    if await session.get(Instrument, canonical) is None:
        return None
    retired = set(
        (
            await session.execute(
                select(InstrumentRedirect.old_instrument_id).where(
                    InstrumentRedirect.new_instrument_id == canonical
                )
            )
        )
        .scalars()
        .all()
    )
    return canonical, (instrument_id if redirect is not None else None), {canonical, *retired}


def linked(
    column: InstrumentedAttribute[uuid.UUID | None],
    values: Collection[uuid.UUID],
    as_of: datetime | None,
) -> ColumnElement[bool]:
    return (
        exists()
        .where(
            EventEntityLink.event_id == MarketEvent.event_id,
            column.in_(values),
            _link_visible(as_of),
        )
        .correlate(MarketEvent)
    )


def linked_through_issuer_of(
    instrument_ids: Collection[uuid.UUID], as_of: datetime | None
) -> ColumnElement[bool]:
    """An event about an issuer that issued the instrument on the day of the event."""

    return (
        exists()
        .where(
            EventEntityLink.event_id == MarketEvent.event_id,
            EventEntityLink.issuer_id == IssuerInstrumentLink.issuer_id,
            IssuerInstrumentLink.instrument_id.in_(instrument_ids),
            IssuerInstrumentLink.relationship_type == RelationshipType.ISSUER.value,
            or_(
                IssuerInstrumentLink.valid_from.is_(None),
                IssuerInstrumentLink.valid_from <= event_day(),
            ),
            or_(
                IssuerInstrumentLink.valid_to.is_(None),
                IssuerInstrumentLink.valid_to >= event_day(),
            ),
            _link_visible(as_of),
        )
        .correlate(MarketEvent)
    )


def linked_to_venue(venue: ColumnElement[bool], as_of: datetime | None) -> ColumnElement[bool]:
    """An event tied to an instrument listed on a venue that satisfies ``venue`` (a market, a
    country), directly or through an issuer that issued such an instrument on the day of it."""

    direct = (
        exists()
        .where(
            EventEntityLink.event_id == MarketEvent.event_id,
            EventEntityLink.instrument_id == Instrument.instrument_id,
            Instrument.primary_venue_id == Venue.venue_id,
            venue,
            _link_visible(as_of),
        )
        .correlate(MarketEvent)
    )
    through_issuer = (
        exists()
        .where(
            EventEntityLink.event_id == MarketEvent.event_id,
            EventEntityLink.issuer_id == IssuerInstrumentLink.issuer_id,
            IssuerInstrumentLink.instrument_id == Instrument.instrument_id,
            IssuerInstrumentLink.relationship_type == RelationshipType.ISSUER.value,
            or_(
                IssuerInstrumentLink.valid_from.is_(None),
                IssuerInstrumentLink.valid_from <= event_day(),
            ),
            or_(
                IssuerInstrumentLink.valid_to.is_(None),
                IssuerInstrumentLink.valid_to >= event_day(),
            ),
            Instrument.primary_venue_id == Venue.venue_id,
            venue,
            _link_visible(as_of),
        )
        .correlate(MarketEvent)
    )
    return or_(direct, through_issuer)


async def entities_for(
    session: AsyncSession, event_ids: Collection[uuid.UUID], as_of: datetime | None
) -> dict[uuid.UUID, list[Entity]]:
    """The companies and instruments each event is tied to, as visible at ``as_of``."""

    found: dict[uuid.UUID, list[Entity]] = {event_id: [] for event_id in event_ids}
    if not found:
        return found
    rows = (
        await session.execute(
            select(
                EventEntityLink,
                Issuer.legal_name,
                Instrument.display_symbol,
                Instrument.display_name,
            )
            .join(MarketEvent, MarketEvent.event_id == EventEntityLink.event_id)
            .outerjoin(Issuer, Issuer.issuer_id == EventEntityLink.issuer_id)
            .outerjoin(Instrument, Instrument.instrument_id == EventEntityLink.instrument_id)
            .where(EventEntityLink.event_id.in_(list(found)), _link_visible(as_of))
            .order_by(EventEntityLink.entity_type, EventEntityLink.created_at)
        )
    ).all()
    for link, legal_name, symbol, display_name in rows:
        name = legal_name if link.entity_type == "ISSUER" else f"{symbol} {display_name}"
        found[link.event_id].append(
            Entity(
                link.entity_type,
                link.issuer_id,
                link.instrument_id,
                str(name),
                link.method,
                link.matched_value,
            )
        )
    return found


async def known_versions(
    session: AsyncSession, news_ids: Collection[uuid.UUID], as_of: datetime | None
) -> dict[uuid.UUID, NewsRevision]:
    """The latest version of each item observed by ``as_of`` (the latest with no ``as_of``)."""

    if not news_ids:
        return {}
    conditions: list[ColumnExpressionArgument[bool]] = [NewsRevision.news_id.in_(news_ids)]
    if as_of is not None:
        conditions.append(NewsRevision.observed_at <= as_of)
    out: dict[uuid.UUID, NewsRevision] = {}
    for revision in (
        (await session.execute(select(NewsRevision).where(*conditions))).scalars().all()
    ):
        if (
            revision.news_id not in out
            or revision.revision_number > out[revision.news_id].revision_number
        ):
            out[revision.news_id] = revision
    return out


async def fill(
    session: AsyncSession,
    events: list[MarketEvent],
    as_of: datetime | None,
    *,
    instrument_ids: Collection[uuid.UUID] = (),
) -> list[EventView]:
    """Add the headline, the number of items and the linked companies, as known at ``as_of``."""

    views = [EventView(e) for e in events]
    if not views:
        return views
    by_id = {v.event.event_id: v for v in views}
    ids = list(by_id)

    # items about each event, as visible then
    item_conditions: list[ColumnExpressionArgument[bool]] = [MarketEventNews.event_id.in_(ids)]
    if as_of is not None:
        item_conditions.append(NewsItem.first_observed_at <= as_of)
    pairs = (
        await session.execute(
            select(MarketEventNews.event_id, NewsItem, NewsSource.display_name)
            .join(NewsItem, NewsItem.news_id == MarketEventNews.news_id)
            .join(NewsSource, NewsSource.source_id == NewsItem.source_id)
            .where(*item_conditions)
        )
    ).all()
    visible_items = {item.news_id: item for _event, item, _name in pairs}
    versions = await known_versions(session, list(visible_items), as_of)
    for event_id, item, source_name in pairs:
        view = by_id[event_id]
        view.source_count += 1
        if item.news_id == view.event.primary_source_news_id or view.headline is None:
            view.headline = versions[item.news_id].title
            view.source_name = source_name
            view.source_status = versions[item.news_id].status
            view.source_url = item.canonical_url

    # companies and instruments, as visible then
    wanted = set(instrument_ids)
    for event_id, entities in (await entities_for(session, ids, as_of)).items():
        view = by_id[event_id]
        view.entities.extend(entities)
        if any(entity.instrument_id in wanted for entity in entities):
            view.scope = "INSTRUMENT"
    if wanted:
        for view in views:
            view.scope = view.scope or "ISSUER"
    return views


async def event_sources(
    session: AsyncSession, event: MarketEvent, as_of: datetime | None
) -> list[SourceView]:
    conditions: list[ColumnExpressionArgument[bool]] = [MarketEventNews.event_id == event.event_id]
    if as_of is not None:
        conditions.append(NewsItem.first_observed_at <= as_of)
    items = (
        (
            await session.execute(
                select(NewsItem)
                .join(MarketEventNews, MarketEventNews.news_id == NewsItem.news_id)
                .where(*conditions)
                .order_by(NewsItem.first_observed_at, NewsItem.news_id)
            )
        )
        .scalars()
        .all()
    )
    versions = await known_versions(session, [i.news_id for i in items], as_of)
    return [
        SourceView(i, versions[i.news_id], i.news_id == event.primary_source_news_id)
        for i in items
        if i.news_id in versions
    ]


__all__ = [
    "Entity",
    "EventView",
    "SourceView",
    "event_sources",
    "fill",
    "instrument_ids_for",
    "known_versions",
    "linked",
    "linked_through_issuer_of",
]
