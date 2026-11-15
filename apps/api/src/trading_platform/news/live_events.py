"""Live delivery of new events (M9.27): tell an open browser that an event was created.

M9.27 reuses the authenticated application WebSocket (``/api/v1/ws/system``) and forbids one socket
per source or instrument. The message is small and carries no article text: the event's id and
type, when this system first knew of it, which instruments it concerns, and when it was written;
the browser refetches what it needs from the REST API.

Events are created by other processes (``news classify``, ``news filings``, a worker), and a
WebSocket exists only in the API process, so the API polls ``market_events`` by the moment each row
was written and publishes what it has not published yet. Polling is used, not a database
notification, because a missed notification is silent and a poll repairs itself.

A transaction stamps its rows when it STARTS and they become visible when it COMMITS, so a row can
appear with a ``created_at`` older than one already seen. Each poll therefore looks back a fixed
window (two minutes) and skips what it has already published; an event committed more than two
minutes after its transaction began is not pushed. That is a bounded, stated limit, not a hidden
one: a socket that reconnects, or a page polling every minute, refetches the truth from the REST
API, and the replay stream (M9.28) is the record.

Nothing is delivered for an event that existed before the API started (the first poll only learns
what is already there), and a failed poll is logged and tried again, never raised: a database
hiccup must not stop the API.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Date, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.api.user_events import UserEventHub
from trading_platform.api.ws_envelope import build_market_event_created_envelope
from trading_platform.core.clock import Clock
from trading_platform.instruments.enums import RelationshipType
from trading_platform.instruments.models import IssuerInstrumentLink
from trading_platform.news.models import EventEntityLink, MarketEvent

logger = logging.getLogger(__name__)

# how far behind the newest row a poll looks, for rows whose transaction committed late
OVERLAP = timedelta(minutes=2)
BATCH = 500
STATS_WINDOW = 500  # deliveries kept for the percentile report


@dataclass(frozen=True)
class LiveEvent:
    event_id: uuid.UUID
    event_type: str
    first_observed_at: datetime
    persisted_at: datetime
    instrument_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class Delivery:
    count: int
    p50_seconds: float | None
    p90_seconds: float | None
    p95_seconds: float | None
    max_seconds: float | None


class LiveStats:
    """How long events waited between being written and being handed to the open sockets (M9.39's
    "persisted to WebSocket" leg). In memory: it describes this API process since it started, which
    is the only place a socket exists."""

    def __init__(self) -> None:
        self._seconds: deque[float] = deque(maxlen=STATS_WINDOW)

    def record(self, seconds: float) -> None:
        self._seconds.append(max(0.0, seconds))

    def snapshot(self) -> Delivery:
        values = sorted(self._seconds)
        if not values:
            return Delivery(0, None, None, None, None)

        def percentile(q: float) -> float:
            # linear interpolation between ranked values, as the database's percentile_cont does
            rank = q * (len(values) - 1)
            low = int(rank)
            high = min(low + 1, len(values) - 1)
            return values[low] + (values[high] - values[low]) * (rank - low)

        return Delivery(len(values), percentile(0.5), percentile(0.9), percentile(0.95), values[-1])


async def _instruments_of(
    session: AsyncSession, events: Sequence[MarketEvent]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """The instruments each event concerns now: those linked directly, and those a linked issuer
    issued on the day of the event."""

    out: dict[uuid.UUID, set[uuid.UUID]] = {e.event_id: set() for e in events}
    if not events:
        return out
    ids = list(out)
    for event_id, instrument_id in (
        await session.execute(
            select(EventEntityLink.event_id, EventEntityLink.instrument_id).where(
                EventEntityLink.event_id.in_(ids),
                EventEntityLink.instrument_id.is_not(None),
                EventEntityLink.retracted_at.is_(None),
            )
        )
    ).all():
        out[event_id].add(instrument_id)
    day = cast(
        func.timezone(
            "UTC", func.coalesce(MarketEvent.event_time, MarketEvent.first_public_observed_at)
        ),
        Date,
    )
    for event_id, instrument_id in (
        await session.execute(
            select(EventEntityLink.event_id, IssuerInstrumentLink.instrument_id)
            .join(MarketEvent, MarketEvent.event_id == EventEntityLink.event_id)
            .join(IssuerInstrumentLink, IssuerInstrumentLink.issuer_id == EventEntityLink.issuer_id)
            .where(
                EventEntityLink.event_id.in_(ids),
                EventEntityLink.retracted_at.is_(None),
                IssuerInstrumentLink.relationship_type == RelationshipType.ISSUER.value,
                or_(
                    IssuerInstrumentLink.valid_from.is_(None),
                    IssuerInstrumentLink.valid_from <= day,
                ),
                or_(IssuerInstrumentLink.valid_to.is_(None), IssuerInstrumentLink.valid_to >= day),
            )
        )
    ).all():
        out[event_id].add(instrument_id)
    return out


async def _rows_since(
    session: AsyncSession,
    since: datetime,
    *,
    after: tuple[datetime, uuid.UUID] | None = None,
    limit: int = BATCH,
) -> list[MarketEvent]:
    """Events written after ``since``, oldest write first. ``after`` resumes a page: only rows past
    that (write time, id)."""

    statement = select(MarketEvent).where(MarketEvent.created_at > since)
    if after is not None:
        moment, event_id = after
        statement = statement.where(
            or_(
                MarketEvent.created_at > moment,
                and_(MarketEvent.created_at == moment, MarketEvent.event_id > event_id),
            )
        )
    return list(
        (
            await session.execute(
                statement.order_by(MarketEvent.created_at, MarketEvent.event_id).limit(limit)
            )
        )
        .scalars()
        .all()
    )


async def _with_instruments(
    session: AsyncSession, rows: Sequence[MarketEvent]
) -> list[tuple[MarketEvent, tuple[uuid.UUID, ...]]]:
    instruments = await _instruments_of(session, rows)
    return [(row, tuple(sorted(instruments[row.event_id], key=str))) for row in rows]


async def events_since(
    session: AsyncSession,
    since: datetime,
    *,
    after: tuple[datetime, uuid.UUID] | None = None,
    limit: int = BATCH,
) -> list[tuple[MarketEvent, tuple[uuid.UUID, ...]]]:
    """Events written after ``since``, oldest write first, with the instruments they concern.
    ``after`` resumes a page: only rows past that (write time, id)."""

    return await _with_instruments(
        session, await _rows_since(session, since, after=after, limit=limit)
    )


class EventPublisher:
    """Publishes each new event once to every connected socket."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        hub: UserEventHub,
        clock: Clock,
        *,
        poll_seconds: float = 1.0,
        overlap: timedelta = OVERLAP,
        stats: LiveStats | None = None,
    ) -> None:
        self._factory = session_factory
        self._hub = hub
        self._clock = clock
        self._poll_seconds = poll_seconds
        self._overlap = overlap
        self.stats = stats
        self._newest: datetime | None = None
        self._seen: dict[uuid.UUID, datetime] = {}

    async def prime(self) -> datetime:
        """Learn what already exists, without announcing it: only events written from now on are
        news to anyone connected. Returns the moment it learned from."""

        started = self._clock.now()
        async with self._factory() as session:
            for event in await self._window(session, started - self._overlap):
                self._seen[event.event_id] = event.created_at
        self._newest = started
        return started

    async def _window(self, session: AsyncSession, since: datetime) -> list[MarketEvent]:
        """Every event written after ``since``, however many pages that takes."""

        out: list[MarketEvent] = []
        after: tuple[datetime, uuid.UUID] | None = None
        while True:
            page = await _rows_since(session, since, after=after, limit=BATCH)
            out.extend(page)
            if len(page) < BATCH:
                return out
            after = (page[-1].created_at, page[-1].event_id)

    async def poll_once(self) -> list[LiveEvent]:
        """Publish the events not published yet; returns them, oldest write first."""

        newest = self._newest if self._newest is not None else await self.prime()
        async with self._factory() as session:
            window = await self._window(session, newest - self._overlap)
            # the window is re-read on every poll, so what was published is dropped BEFORE the
            # instruments are looked up: a busy minute costs one extra query per new event, not per
            # poll
            found = await _with_instruments(
                session, [e for e in window if e.event_id not in self._seen]
            )
        published: list[LiveEvent] = []
        for event, instrument_ids in found:
            self._seen[event.event_id] = event.created_at
            newest = max(newest, event.created_at)
            live = LiveEvent(
                event.event_id,
                event.event_type,
                event.first_public_observed_at,
                event.created_at,
                instrument_ids,
            )
            now = self._clock.now()
            envelope = build_market_event_created_envelope(
                event_id=str(live.event_id),
                event_type=live.event_type,
                first_observed_at=live.first_observed_at,
                persisted_at=live.persisted_at,
                instrument_ids=[str(i) for i in live.instrument_ids],
            )
            if self._hub.publish_all(envelope) and self.stats is not None:
                self.stats.record((now - live.persisted_at).total_seconds())
            published.append(live)
        self._newest = newest
        horizon = newest - 2 * self._overlap
        for event_id in [e for e, at in self._seen.items() if at < horizon]:
            del self._seen[event_id]
        return published

    async def run(self, stop: asyncio.Event) -> None:
        """Poll until ``stop`` is set. A failure is logged and retried, never raised."""

        failing = False
        while not stop.is_set():
            try:
                await self.poll_once()
                if failing:
                    logger.info("live event polling recovered")
                failing = False
            except asyncio.CancelledError:
                raise
            except Exception:
                if not failing:  # one line per streak, not one per second
                    logger.warning("live event polling failed; will retry", exc_info=True)
                failing = True
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._poll_seconds)
            except TimeoutError:
                pass


__all__ = [
    "BATCH",
    "OVERLAP",
    "Delivery",
    "EventPublisher",
    "LiveEvent",
    "LiveStats",
    "events_since",
]
