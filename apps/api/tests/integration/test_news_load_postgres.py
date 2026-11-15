"""Load and soak on real PostgreSQL (M9.41: the 10k-item batch, the 100-event/min burst; M9.39).

By default the tests run at a fraction of the spec's size so the suite stays quick; set
``RUN_LOAD_TESTS=1`` (``make news-load``) for the real sizes: a 10,000-item feed and 100 events in
a minute. The rules under test hold at any size: a batch is stored once per item, in one poll, and
polling it again adds nothing; paging through it by cursor neither repeats nor skips an item, even
while new ones arrive; a burst of events reaches every open socket exactly once, in the order it
was written, inside M9.39's persisted-to-WebSocket target; and many polls of a changing feed leave
exactly the rows the changes explain.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import random
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import trading_platform.db.models  # noqa: F401
import trading_platform.instruments.models  # noqa: F401
from tests.integration.conftest import Factory
from tests.integration.test_news_api_postgres import api  # noqa: F401
from tests.integration.test_news_collector_postgres import Harness, Server, ok, source  # noqa: F401
from tests.integration.test_news_live_events_postgres import add_event
from trading_platform.api.user_events import MAX_QUEUED_EVENTS, UserEventHub
from trading_platform.core.clock import SystemClock
from trading_platform.core.config import Settings
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.collector import PollOutcome
from trading_platform.news.live_events import EventPublisher, LiveStats
from trading_platform.news.models import (
    NewsIngestionRun,
    NewsItem,
    NewsRevision,
    RawNewsObservation,
)

FULL = os.environ.get("RUN_LOAD_TESTS") == "1"
ITEMS = 10_000 if FULL else 400  # M9.41: "10k-item batch"
CHANGED = 100 if FULL else 20
EVENTS = 100 if FULL else 30  # M9.41: "100-event/min burst"
BURST_SECONDS = 60.0 if FULL else 6.0
SOAK_CYCLES = 60 if FULL else 12
# a floor, not a goal: the batch was measured at ~170 items/s on a development machine
MIN_ITEMS_PER_SECOND = 25
PERSIST_TO_SOCKET_P95_SECONDS = 0.5  # M9.39's initial local target (an inference there)
OWNER = uuid.UUID(int=1)
BASE = datetime(2026, 9, 18, 11, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


def pubdate(seconds: int) -> str:
    return (BASE - timedelta(seconds=seconds)).strftime("%a, %d %b %Y %H:%M:%S GMT")


def big_feed(count: int, *, changed: int = 0, first: int = 0) -> bytes:
    """``count`` items numbered from ``first``; the first ``changed`` of them carry an edited
    headline. Three items in a row share a publication time, so page boundaries fall among ties."""

    parts = []
    for i in range(first, first + count):
        edited = " (updated)" if i - first < changed else ""
        parts.append(
            f"<item><title>Headline number {i}{edited} on the central bank decision</title>"
            f"<guid>g{i}</guid><link>https://feeds.example.org/p/{i}</link>"
            f"<description>Summary of item {i}: {'words ' * 30}</description>"
            f"<pubDate>{pubdate(i // 3)}</pubDate></item>"
        )
    return f"<rss><channel><title>Press</title>{''.join(parts)}</channel></rss>".encode()


async def count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def fingerprint(factory: Factory) -> str:
    """A hash of every item's id and first-observed time: it must never move."""

    async with factory() as session:
        rows = (
            await session.execute(
                select(NewsItem.news_id, NewsItem.first_observed_at).order_by(NewsItem.news_id)
            )
        ).all()
    return hashlib.sha256(repr([(str(i), t.isoformat()) for i, t in rows]).encode()).hexdigest()


# ---- the batch -----------------------------------------------------------------------------


async def test_a_large_batch_is_stored_once_per_item_and_polling_it_again_adds_nothing(
    factory: Factory,
    store: RawArtifactStore,
    source,  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    harness = Harness(factory, store)
    body = big_feed(ITEMS)
    assert len(body) < 8 * 1024 * 1024  # inside the parser's size limit, as a real feed must be

    started = time.perf_counter()
    first = await harness.poll(Server(ok(body)))
    took = time.perf_counter() - started
    assert first.outcome is PollOutcome.OK
    assert (first.items_seen, first.items_new, first.items_revised) == (ITEMS, ITEMS, 0)
    assert first.items_skipped == 0
    assert ITEMS / took >= MIN_ITEMS_PER_SECOND, f"{ITEMS} items in {took:.1f}s"
    assert await count(factory, NewsItem) == ITEMS
    assert await count(factory, NewsRevision) == ITEMS
    assert await count(factory, RawNewsObservation) == ITEMS
    before = await fingerprint(factory)

    # a 304 costs nothing
    not_modified = await harness.poll(Server(httpx.Response(304)))
    assert not_modified.outcome is PollOutcome.NOT_MODIFIED
    assert not_modified.items_seen == 0

    # the same feed again with no validator: every item is read and none is new
    again = await harness.poll(Server(ok(body, etag=None)))
    assert (again.items_seen, again.items_new, again.items_revised) == (ITEMS, 0, 0)
    assert await count(factory, NewsItem) == ITEMS
    assert await count(factory, RawNewsObservation) == ITEMS  # no observation row per repeat

    # a few edited headlines become revisions of the same items, and nothing else changes
    edited = await harness.poll(Server(ok(big_feed(ITEMS, changed=CHANGED), etag=None)))
    assert (edited.items_new, edited.items_revised) == (0, CHANGED)
    assert await count(factory, NewsItem) == ITEMS
    assert await count(factory, NewsRevision) == ITEMS + CHANGED
    assert await count(factory, RawNewsObservation) == ITEMS + CHANGED
    assert await fingerprint(factory) == before  # first-observed times never moved

    async with factory() as session:
        runs = (
            (await session.execute(select(NewsIngestionRun).order_by(NewsIngestionRun.started_at)))
            .scalars()
            .all()
        )
    assert [r.outcome for r in runs] == ["OK", "NOT_MODIFIED", "OK", "OK"]
    assert [r.items_new for r in runs] == [ITEMS, 0, 0, 0]
    assert runs[-1].items_revised == CHANGED


async def test_paging_a_large_feed_by_cursor_neither_repeats_nor_skips_while_new_items_arrive(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
    source,  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    harness = Harness(factory, store)
    await harness.poll(Server(ok(big_feed(ITEMS))))
    async with factory() as session:
        originals = {str(n) for (n,) in (await session.execute(select(NewsItem.news_id))).all()}
    ties, newer = 10, 20
    page_size = 100
    pages = 0
    seen: list[str] = []
    cursor: str | None = None
    with api:
        while True:
            url = f"/api/v1/news?limit={page_size}" + (f"&cursor={cursor}" if cursor else "")
            body = api.get(url).json()
            seen += [item["news_id"] for item in body["items"]]
            pages += 1
            if pages == 2:
                # items that share every first-seen time of the items being read
                await harness.poll(Server(ok(big_feed(ties, first=ITEMS), etag=None)))
            if pages == 3:
                # and items that are newer than all of them
                harness.clock.advance(timedelta(minutes=1))
                await harness.poll(Server(ok(big_feed(newer, first=ITEMS + ties), etag=None)))
            cursor = body["next_cursor"]
            if cursor is None:
                break
    assert len(seen) == len(set(seen))  # no repeat
    assert originals <= set(seen)  # no skip: every item that was there when reading began
    async with factory() as session:
        rows = (await session.execute(select(NewsItem.news_id, NewsItem.first_observed_at))).all()
    first_time = min(seen_at for _id, seen_at in rows)
    behind = {str(i) for i, seen_at in rows if seen_at == first_time} - originals
    arrived_newer = {str(i) for i, seen_at in rows if seen_at > first_time}
    assert (len(behind), len(arrived_newer), len(originals)) == (ties, newer, ITEMS)
    assert not arrived_newer & set(seen)  # newer than the cursor: first on the next first page
    assert set(seen) - originals <= behind  # anything else that appeared arrived behind it


# ---- a changing feed over many polls -------------------------------------------------------


async def test_many_polls_of_a_changing_feed_leave_exactly_the_rows_the_changes_explain(
    factory: Factory,
    store: RawArtifactStore,
    source,  # type: ignore[no-untyped-def]  # noqa: F811
) -> None:
    harness = Harness(factory, store)
    size, added, edited = 150, 5, 2
    total = size
    revisions = size
    await harness.poll(Server(ok(big_feed(size))))
    seen_first: dict[str, datetime] = {}
    for cycle in range(1, SOAK_CYCLES + 1):
        harness.clock.advance(timedelta(minutes=1))
        # a rolling feed: the oldest items drop off, new ones appear, two headlines are edited
        window_start = cycle * added
        body = big_feed(size, first=window_start, changed=edited)
        result = await harness.poll(Server(ok(body, etag=None)))
        assert result.outcome is PollOutcome.OK
        assert (result.items_new, result.items_revised) == (added, edited), cycle
        total += added
        revisions += added + edited
        if cycle % 4 == 0:
            async with factory() as session:
                rows = (
                    await session.execute(select(NewsItem.news_id, NewsItem.first_observed_at))
                ).all()
            for news_id, first_seen in rows:
                assert seen_first.setdefault(str(news_id), first_seen) == first_seen
    assert await count(factory, NewsItem) == total
    assert await count(factory, NewsRevision) == revisions
    assert await count(factory, RawNewsObservation) == revisions
    assert await count(factory, NewsIngestionRun) == SOAK_CYCLES + 1


# ---- the burst -----------------------------------------------------------------------------


async def test_a_burst_of_events_reaches_every_socket_once_in_order_inside_the_target(
    factory: Factory,
) -> None:
    poll = Settings.model_fields["news_live_event_poll_seconds"].default
    assert 0 < poll <= PERSIST_TO_SOCKET_P95_SECONDS / 2  # a longer poll cannot meet the target
    hub = UserEventHub()
    stats = LiveStats()
    live = EventPublisher(factory, hub, SystemClock(), poll_seconds=poll, stats=stats)
    await live.prime()
    sockets = [hub.subscribe(OWNER) for _ in range(5)]
    received: list[list[tuple[str, float, str]]] = [[] for _ in sockets]

    async def read(index: int) -> None:
        while True:
            envelope = await sockets[index].next()
            assert envelope is not None, "a burst of this size must not need a resync"
            received[index].append(
                (envelope.payload["event_id"], time.time(), envelope.payload["persisted_at"])
            )

    readers = [asyncio.create_task(read(i)) for i in range(len(sockets))]
    stop = asyncio.Event()
    publishing = asyncio.create_task(live.run(stop))
    rng = random.Random(7)
    moments = sorted(rng.uniform(0, BURST_SECONDS) for _ in range(EVENTS))
    written: list[str] = []
    loop = asyncio.get_running_loop()
    started = loop.time()
    for moment in moments:
        await asyncio.sleep(max(0.0, started + moment - loop.time()))
        written.append(str(await add_event(factory)))
    await asyncio.sleep(poll * 3 + 0.5)
    stop.set()
    await publishing
    for task in readers:
        task.cancel()
    await asyncio.gather(*readers, return_exceptions=True)

    assert EVENTS <= MAX_QUEUED_EVENTS  # one burst fits a socket's queue even if nothing reads
    for got in received:
        assert [event_id for event_id, _at, _persisted in got] == written  # all, once, in order
    delay = stats.snapshot()
    assert delay.count == EVENTS
    assert delay.p95_seconds is not None and delay.p95_seconds < PERSIST_TO_SOCKET_P95_SECONDS
    # and from the row to the socket's reader, which is what a browser would see
    waits = sorted(
        at - datetime.fromisoformat(persisted).timestamp()
        for got in received
        for _event_id, at, persisted in got
    )
    assert waits[int(0.95 * (len(waits) - 1))] < PERSIST_TO_SOCKET_P95_SECONDS


async def test_a_socket_that_never_reads_is_told_to_resync_not_buffered_without_limit(
    factory: Factory,
) -> None:
    hub = UserEventHub()
    live = EventPublisher(factory, hub, SystemClock(), poll_seconds=0.25)
    await live.prime()
    idle = hub.subscribe(OWNER)
    for _ in range(MAX_QUEUED_EVENTS + 20):
        await add_event(factory)
    published = await live.poll_once()
    assert len(published) == MAX_QUEUED_EVENTS + 20
    assert len(idle._queue) < MAX_QUEUED_EVENTS  # noqa: SLF001 - bounded
    assert await idle.next() is None  # "you missed some: resync"
