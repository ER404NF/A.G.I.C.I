"""Replay: the events, in the order this system came to know them (M9.28, M9.18, M9.14).

Research and AI evaluation must be able to walk the past exactly as it unfolded here, so a strategy
or a model sees an event when this system saw it and not a moment sooner. The stream is ordered by
``available_to_system_at`` and has four kinds of entry, each stamped with the moment it became
known:

* ``EVENT_KNOWN``    an event first became known, with its headline, its type, the companies it is
                     tied to and the status of the item behind it AS OF THAT MOMENT
* ``EVENT_UPDATED``  the item behind an event changed: the publisher edited it, or a person recorded
                     a correction or retraction (so the original claim and the later retraction each
                     keep the time they became available, M9.18)
* ``LINK_ADDED``     a link to a company that did not exist when the event became known (a person's)
* ``LINK_RETRACTED`` a link that turned out to be wrong

A link an exact rule made from what the event carried is as old as the event, so it is part of
``EVENT_KNOWN`` and not a separate entry (the same rule the point-in-time reads use, ADR-0035).

The order is total and stable: by time, then by kind (known before updated before link added before
link retracted), then by id. Folding a prefix of the stream up to T gives exactly what
``GET /events?as_of=T`` shows; a test holds the two to each other.

Times are when this system first knew. An item imported in bulk is knowable only from the import
(ADR-0029): the stream says so rather than pretending otherwise.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import String, and_, cast, false, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.models import Instrument, Issuer
from trading_platform.news.event_queries import EXACT_METHODS
from trading_platform.news.models import (
    EventEntityLink,
    MarketEvent,
    NewsItem,
    NewsRevision,
    NewsSource,
)


class Kind(StrEnum):
    EVENT_KNOWN = "EVENT_KNOWN"
    EVENT_UPDATED = "EVENT_UPDATED"
    LINK_ADDED = "LINK_ADDED"
    LINK_RETRACTED = "LINK_RETRACTED"


RANK = {Kind.EVENT_KNOWN: 0, Kind.EVENT_UPDATED: 1, Kind.LINK_ADDED: 2, Kind.LINK_RETRACTED: 3}

NOTE = (
    "Times are when this system first knew, in UTC. An item imported in bulk is knowable only from "
    "the import, not from when it was published."
)


@dataclass(frozen=True)
class Position:
    """Where a reader stopped: everything up to and including this entry has been read."""

    at: datetime
    rank: int
    ref: str


@dataclass(frozen=True)
class Entry:
    kind: Kind
    at: datetime
    ref: str  # an id that is unique within the kind, for a total order
    event_id: uuid.UUID
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def position(self) -> Position:
        return Position(self.at, RANK[self.kind], self.ref)

    @property
    def order(self) -> tuple[datetime, int, str]:
        """The total order of the stream: time, then kind, then id."""

        return (self.at, RANK[self.kind], self.ref)


def _after(at_column: Any, ref_column: Any, kind: Kind, after: Position | None) -> Any:
    """Keyset condition: strictly after ``after`` in (time, kind rank, ref) order."""

    if after is None:
        return None
    rank = RANK[kind]
    if rank > after.rank:
        same_instant: Any = true()  # a later kind at the same instant comes after
    elif rank == after.rank:
        same_instant = cast(ref_column, String) > after.ref
    else:
        same_instant = false()
    return or_(at_column > after.at, and_(at_column == after.at, same_instant))


def _window(at_column: Any, start: datetime | None, end: datetime | None) -> list[Any]:
    conditions: list[Any] = []
    if start is not None:
        conditions.append(at_column >= start)
    if end is not None:
        conditions.append(at_column <= end)
    return conditions


def _link_data(link: EventEntityLink, name: str | None) -> dict[str, Any]:
    return {
        "link_id": link.link_id,
        "entity_type": link.entity_type,
        "issuer_id": link.issuer_id,
        "instrument_id": link.instrument_id,
        "name": name or "",
        "method": link.method,
        "matched_value": link.matched_value,
        "note": link.note,
    }


async def _names(session: AsyncSession, links: list[EventEntityLink]) -> dict[uuid.UUID, str]:
    issuers = {link.issuer_id for link in links if link.issuer_id is not None}
    instruments = {link.instrument_id for link in links if link.instrument_id is not None}
    names: dict[uuid.UUID, str] = {}
    if issuers:
        for issuer_id, legal_name in (
            await session.execute(
                select(Issuer.issuer_id, Issuer.legal_name).where(Issuer.issuer_id.in_(issuers))
            )
        ).all():
            names[issuer_id] = legal_name
    if instruments:
        for instrument_id, symbol, display in (
            await session.execute(
                select(
                    Instrument.instrument_id, Instrument.display_symbol, Instrument.display_name
                ).where(Instrument.instrument_id.in_(instruments))
            )
        ).all():
            names[instrument_id] = f"{symbol} {display}"
    return names


def _available(link: EventEntityLink, event: MarketEvent) -> datetime:
    return event.first_public_observed_at if link.method in EXACT_METHODS else link.created_at


async def _known(
    session: AsyncSession,
    start: datetime | None,
    end: datetime | None,
    after: Position | None,
    n: int,
) -> list[Entry]:
    at = MarketEvent.first_public_observed_at
    statement = select(MarketEvent).where(*_window(at, start, end))
    keyset = _after(at, MarketEvent.event_id, Kind.EVENT_KNOWN, after)
    if keyset is not None:
        statement = statement.where(keyset)
    events = list(
        (await session.execute(statement.order_by(at, cast(MarketEvent.event_id, String)).limit(n)))
        .scalars()
        .all()
    )
    if not events:
        return []
    ids = [e.event_id for e in events]
    news_ids = [e.primary_source_news_id for e in events if e.primary_source_news_id is not None]
    revisions: dict[uuid.UUID, list[NewsRevision]] = {}
    sources: dict[uuid.UUID, tuple[str | None, str]] = {}
    if news_ids:
        for revision in (
            (
                await session.execute(
                    select(NewsRevision)
                    .where(NewsRevision.news_id.in_(news_ids))
                    .order_by(NewsRevision.revision_number)
                )
            )
            .scalars()
            .all()
        ):
            revisions.setdefault(revision.news_id, []).append(revision)
        for news_id, url, name in (
            await session.execute(
                select(NewsItem.news_id, NewsItem.canonical_url, NewsSource.display_name)
                .join(NewsSource, NewsSource.source_id == NewsItem.source_id)
                .where(NewsItem.news_id.in_(news_ids))
            )
        ).all():
            sources[news_id] = (url, name)
    links = list(
        (await session.execute(select(EventEntityLink).where(EventEntityLink.event_id.in_(ids))))
        .scalars()
        .all()
    )
    names = await _names(session, links)
    by_event: dict[uuid.UUID, list[EventEntityLink]] = {}
    for link in links:
        by_event.setdefault(link.event_id, []).append(link)

    entries: list[Entry] = []
    for event in events:
        known_at = event.first_public_observed_at
        version = None
        if event.primary_source_news_id is not None:
            held = [
                r
                for r in revisions.get(event.primary_source_news_id, [])
                if r.observed_at <= known_at
            ]
            version = held[-1] if held else None
        url, source_name = sources.get(event.primary_source_news_id, (None, None))  # type: ignore[arg-type]
        visible = [
            link
            for link in by_event.get(event.event_id, [])
            if _available(link, event) <= known_at
            and (link.retracted_at is None or link.retracted_at > known_at)
        ]
        entries.append(
            Entry(
                Kind.EVENT_KNOWN,
                known_at,
                str(event.event_id),
                event.event_id,
                {
                    "event_type": event.event_type,
                    "event_time": event.event_time,
                    "confidence": event.confidence,
                    "classification_rule": event.classification_rule,
                    "headline": None if version is None else version.title,
                    "source_name": source_name,
                    "source_url": url,
                    "source_status": None if version is None else version.status,
                    "entities": [
                        _link_data(link, names.get(link.issuer_id or link.instrument_id))  # type: ignore[arg-type]
                        for link in visible
                    ],
                },
            )
        )
    return entries


async def _updated(
    session: AsyncSession,
    start: datetime | None,
    end: datetime | None,
    after: Position | None,
    n: int,
) -> list[Entry]:
    at = NewsRevision.observed_at
    statement = (
        select(MarketEvent.event_id, NewsRevision)
        .join(NewsRevision, NewsRevision.news_id == MarketEvent.primary_source_news_id)
        .where(
            NewsRevision.revision_number > 1,
            # a version seen no later than the event became known is already part of EVENT_KNOWN
            NewsRevision.observed_at > MarketEvent.first_public_observed_at,
            *_window(at, start, end),
        )
    )
    keyset = _after(at, NewsRevision.news_revision_id, Kind.EVENT_UPDATED, after)
    if keyset is not None:
        statement = statement.where(keyset)
    rows = (
        await session.execute(
            statement.order_by(at, cast(NewsRevision.news_revision_id, String)).limit(n)
        )
    ).all()
    return [
        Entry(
            Kind.EVENT_UPDATED,
            revision.observed_at,
            str(revision.news_revision_id),
            event_id,
            {
                "news_id": revision.news_id,
                "revision_number": revision.revision_number,
                "headline": revision.title,
                "status": revision.status,
                "basis": revision.basis,
                "note": revision.note,
            },
        )
        for event_id, revision in rows
    ]


async def _link_entries(
    session: AsyncSession,
    kind: Kind,
    start: datetime | None,
    end: datetime | None,
    after: Position | None,
    n: int,
) -> list[Entry]:
    at: Any
    if kind is Kind.LINK_ADDED:
        at = EventEntityLink.created_at
        extra = [
            EventEntityLink.method.not_in(EXACT_METHODS),
            # a link made before the event was known is part of EVENT_KNOWN
            EventEntityLink.created_at > MarketEvent.first_public_observed_at,
        ]
    else:
        at = EventEntityLink.retracted_at
        extra = [EventEntityLink.retracted_at.is_not(None)]
    statement = (
        select(EventEntityLink)
        .join(MarketEvent, MarketEvent.event_id == EventEntityLink.event_id)
        .where(*extra, *_window(at, start, end))
    )
    keyset = _after(at, EventEntityLink.link_id, kind, after)
    if keyset is not None:
        statement = statement.where(keyset)
    links = list(
        (
            await session.execute(
                statement.order_by(at, cast(EventEntityLink.link_id, String)).limit(n)
            )
        )
        .scalars()
        .all()
    )
    names = await _names(session, links)
    entries: list[Entry] = []
    for link in links:
        moment = link.created_at if kind is Kind.LINK_ADDED else link.retracted_at
        if moment is None:  # selected on it, so this cannot happen; skip rather than guess
            continue
        data = _link_data(link, names.get(link.issuer_id or link.instrument_id))  # type: ignore[arg-type]
        if kind is Kind.LINK_RETRACTED:
            data["retraction_note"] = link.retraction_note
        entries.append(Entry(kind, moment, str(link.link_id), link.event_id, data))
    return entries


async def replay(
    session: AsyncSession,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    after: Position | None = None,
    limit: int = 100,
) -> list[Entry]:
    """The next ``limit`` entries of the stream, in order, after ``after`` and inside the window."""

    n = limit
    merged = [
        *await _known(session, start, end, after, n),
        *await _updated(session, start, end, after, n),
        *await _link_entries(session, Kind.LINK_ADDED, start, end, after, n),
        *await _link_entries(session, Kind.LINK_RETRACTED, start, end, after, n),
    ]
    merged.sort(key=lambda e: e.order)
    return merged[:limit]
