"""Latency telemetry on real PostgreSQL (M9.39): how late each source's items reach this app.

The rules under test: publisher time to first sight is computed only from publisher times with a
known zone; a publisher's clock running ahead is counted apart and never averaged in as a negative;
items outside the window are not counted; the filing bridge's items have no observe-to-persist
leg; the legs that cannot be measured are listed rather than reported as zero; and the doctor
says what is and is not measured.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_normalize_postgres import SEEN_AFTER, load_world
from tests.integration.test_news_doctor_postgres import CONFIG, doctor
from tests.integration.test_news_filing_events_postgres import bridge
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.core.clock import FrozenClock
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.doctor import State
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.latency import source_latency, unmeasured_legs
from trading_platform.news.models import NewsIngestionRun
from trading_platform.news.registry import sync_sources

# whole seconds: a publisher's RFC 822 time has none to spare, so a fraction would show as latency
NOW = datetime.now(UTC).replace(microsecond=0)


def rfc822(moment: datetime) -> str:
    return moment.strftime("%a, %d %b %Y %H:%M:%S GMT")


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


@pytest.fixture
def api(settings_factory, factory: Factory):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def real_session() -> AsyncIterator:  # type: ignore[type-arg]
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_session
    app.dependency_overrides[get_clock] = lambda: FrozenClock(NOW + timedelta(minutes=5))
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


async def put(  # type: ignore[no-untyped-def]
    factory, store, item_id, *, seen, published=None, source="fed_press", title=None
):
    async with factory() as session:
        await observe_item(
            session,
            store,
            source,
            IncomingItem(
                title=title or f"Item {item_id}",
                source_item_id=item_id,
                published_at=None if published is None else rfc822(published),
            ),
            Fetch("https://fed.example.gov/press.xml", seen, 200, b"<x/>"),
        )
        await session.commit()


async def seed_sources(factory: Factory) -> None:
    async with factory() as session:
        await sync_sources(session, CONFIG)
        await session.commit()


async def test_publish_to_first_seen_is_counted_per_source_and_a_publisher_clock_ahead_apart(
    factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    seen = NOW
    for item_id, delay in (("a", 5), ("b", 60), ("c", 300), ("d", 120)):
        await put(factory, store, item_id, seen=seen, published=seen - timedelta(seconds=delay))
    await put(factory, store, "future", seen=seen, published=seen + timedelta(hours=1))
    await put(factory, store, "unstated", seen=seen)  # no publisher time at all
    async with factory() as session:
        (row,) = await source_latency(session, seen - timedelta(hours=1), seen + timedelta(hours=1))
    assert (row.source_id, row.items) == ("fed_press", 6)
    leg = row.publish_to_first_observed
    assert leg.count == 4  # the future item and the one with no time are not in it
    assert (leg.p50_seconds, leg.max_seconds) == (90.0, 300.0)  # 5, 60, 120, 300
    # linear interpolation between ranked values: 90% sits 70% of the way from 120 to 300 s
    assert leg.p90_seconds == pytest.approx(246.0) and leg.p95_seconds == pytest.approx(273.0)
    assert row.publisher_clock_ahead == 1  # counted, never a negative latency


async def test_a_time_the_publisher_gave_without_a_zone_is_not_used(
    factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    async with factory() as session:
        await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(
                title="Bare time",
                source_item_id="bare",
                published_at=(NOW - timedelta(minutes=3)).strftime("%Y-%m-%d %H:%M:%S"),
            ),
            Fetch("https://fed.example.gov/press.xml", NOW, 200, b"<x/>"),
        )
        await session.commit()
        (row,) = await source_latency(session, NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    assert row.items == 1 and row.publish_to_first_observed.count == 0  # no zone: no UTC: no claim


async def test_observe_to_persist_is_measured_for_collected_items_and_is_small(
    factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    for n in range(5):
        await put(factory, store, f"p{n}", seen=datetime.now(UTC), published=datetime.now(UTC))
    async with factory() as session:
        start = datetime.now(UTC) - timedelta(minutes=5)
        (row,) = await source_latency(session, start, datetime.now(UTC) + timedelta(minutes=5))
    leg = row.observe_to_persist
    assert leg.count == 5
    assert leg.p95_seconds is not None and 0 <= leg.p95_seconds < 5  # a row written right after
    # a sighting dated in the future of the write is not a negative latency: it is left out
    await put(factory, store, "later", seen=datetime.now(UTC) + timedelta(hours=1))
    async with factory() as session:
        (again,) = await source_latency(session, start, datetime.now(UTC) + timedelta(hours=2))
    assert again.observe_to_persist.count == 5 and again.items == 6


async def test_items_outside_the_window_are_not_counted(
    factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    old = NOW - timedelta(days=30)
    await put(factory, store, "old", seen=old, published=old - timedelta(seconds=10))
    await put(factory, store, "new", seen=NOW, published=NOW - timedelta(seconds=20))
    async with factory() as session:
        (recent,) = await source_latency(session, NOW - timedelta(days=1), NOW + timedelta(hours=1))
        (everything,) = await source_latency(
            session, NOW - timedelta(days=60), NOW + timedelta(hours=1)
        )
        none = await source_latency(session, NOW - timedelta(days=90), NOW - timedelta(days=60))
    assert recent.items == 1 and recent.publish_to_first_observed.p50_seconds == 20.0
    assert everything.items == 2 and everything.publish_to_first_observed.count == 2
    assert none == []


async def test_the_filing_bridge_has_a_publish_leg_but_no_observe_to_persist_leg(
    factory: Factory, store: RawArtifactStore
) -> None:
    await load_world(factory, store)
    await bridge(factory, store)
    async with factory() as session:
        (row,) = await source_latency(
            session, datetime(2026, 1, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC)
        )
    assert row.source_id == "sec_filings" and row.items == 3
    # each filing was seen thirty seconds after the regulator stamped it
    assert row.publish_to_first_observed.count == 3
    assert row.publish_to_first_observed.p50_seconds == SEEN_AFTER.total_seconds()
    assert row.observe_to_persist.count == 0  # its first sight is M8's, not this bridge's write


async def read(
    factory: Factory,
    started: datetime,
    outcome: str = "OK",
    url: str = "https://fed.example.gov/press.xml",
) -> None:
    """A poll of the feed that took five seconds."""

    async with factory() as session:
        session.add(
            NewsIngestionRun(
                run_id=uuid.uuid4(),
                source_id="fed_press",
                feed_url=url,
                started_at=started,
                finished_at=started + timedelta(seconds=5),
                outcome=outcome,
            )
        )
        await session.commit()


async def test_what_a_feed_already_held_when_first_read_is_history_not_delay(
    factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    first = NOW - timedelta(hours=2)
    # a read that failed and one that found nothing new are not the first successful read
    await read(factory, first - timedelta(hours=1), "FETCH_FAILED")
    await read(factory, first - timedelta(minutes=30), "NOT_MODIFIED")
    await read(factory, first)
    # what that first read found had been published weeks earlier; one item even claims the future
    for n in (1, 2):
        await put(
            factory,
            store,
            f"old-{n}",
            seen=first + timedelta(seconds=2),
            published=first - timedelta(days=40),
        )
    await put(
        factory,
        store,
        "odd",
        seen=first + timedelta(seconds=2),
        published=first + timedelta(days=1),
    )
    # and one seen at the very moment that read finished is still part of it
    await put(
        factory,
        store,
        "edge",
        seen=first + timedelta(seconds=5),
        published=first - timedelta(days=40),
    )
    # later reads find new items: these are the delay
    await read(factory, NOW - timedelta(hours=1))
    await put(
        factory,
        store,
        "new-1",
        seen=NOW - timedelta(hours=1) + timedelta(seconds=1),
        published=NOW - timedelta(hours=1) - timedelta(seconds=30),
    )
    await put(
        factory,
        store,
        "ahead",
        seen=NOW - timedelta(hours=1) + timedelta(seconds=2),
        published=NOW - timedelta(hours=1) + timedelta(minutes=10),
    )
    async with factory() as session:
        (row,) = await source_latency(session, NOW - timedelta(days=1), NOW)
    assert row.items == 6 and row.backlog == 4
    assert row.publish_to_first_observed.count == 1
    assert row.publish_to_first_observed.p50_seconds == 31.0  # not the 40 days of history
    assert row.publisher_clock_ahead == 1  # the later item; the backlog's odd one is not counted
    # the collector's own write is measured for every item, backlog or not
    assert row.observe_to_persist.count == 6


async def test_an_item_from_another_feed_is_history_only_for_its_own_first_read(
    factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    other = "https://fed.example.gov/speeches.xml"
    await read(factory, NOW - timedelta(days=3), url=other)  # the other feed was read long ago
    await read(factory, NOW - timedelta(minutes=10))  # this feed's first read is recent
    await put(
        factory,
        store,
        "a",
        seen=NOW - timedelta(minutes=10) + timedelta(seconds=1),
        published=NOW - timedelta(minutes=10) - timedelta(seconds=9),
    )
    async with factory() as session:
        (row,) = await source_latency(session, NOW - timedelta(days=1), NOW)
    assert row.backlog == 1 and row.publish_to_first_observed.count == 0


async def test_the_route_reports_each_source_and_says_what_it_cannot_measure(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    await put(factory, store, "a", seen=NOW, published=NOW - timedelta(seconds=30))
    with api:
        body = api.get("/api/v1/news/latency?hours=24").json()
        wide = api.get("/api/v1/news/latency?hours=2160")
        too_wide = api.get("/api/v1/news/latency?hours=2161")
        zero = api.get("/api/v1/news/latency?hours=0")
    (source,) = body["sources"]
    assert (source["source_id"], source["source_name"], source["items"]) == (
        "fed_press",
        "Federal Reserve press releases",
        1,
    )
    assert source["publish_to_first_observed"]["p50_seconds"] == 30.0
    assert source["observe_to_persist"]["count"] == 1
    assert source["backlog_items"] == 0 and source["publisher_clock_ahead"] == 0
    # no socket is open in this app, so nothing was delivered and both legs are unmeasured
    assert body["unmeasured"] == list(unmeasured_legs(False)) and len(body["unmeasured"]) == 2
    assert body["live_delivery"] is None
    assert body["observe_to_persist_p95_target_seconds"] == 2.0
    assert "outside" not in body["note"] and "does not control" in body["note"]
    assert wide.status_code == 200 and too_wide.status_code == zero.status_code == 422
    # the route is not mistaken for an item id
    assert api.get("/api/v1/news/latency").status_code == 200


async def test_the_route_reports_the_delivery_leg_when_the_live_publisher_is_running(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    from trading_platform.news.latency import LEG_RENDER
    from trading_platform.news.live_events import LiveStats

    await seed_sources(factory)
    stats = LiveStats()
    for seconds in (0.2, 0.4, 0.6):
        stats.record(seconds)
    with api:
        api.app.state.live_event_stats = stats  # what the lifespan sets when delivery is on
        body = api.get("/api/v1/news/latency").json()
    leg = body["live_delivery"]
    assert leg["count"] == 3 and leg["p50_seconds"] == pytest.approx(0.4)
    assert leg["max_seconds"] == pytest.approx(0.6)
    # the delivery leg is measured now; only the browser's own clock is left unmeasured
    assert body["unmeasured"] == [LEG_RENDER]
    with api:
        api.app.state.live_event_stats = LiveStats()  # on, but nothing delivered yet
        empty = api.get("/api/v1/news/latency").json()
    assert empty["live_delivery"]["count"] == 0 and empty["live_delivery"]["p50_seconds"] is None
    assert empty["unmeasured"] == [LEG_RENDER]


async def test_the_route_needs_the_owner(settings_factory) -> None:  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/v1/news/latency").status_code == 401


async def test_the_doctor_says_what_is_measured_and_what_is_not(
    factory: Factory, store: RawArtifactStore
) -> None:
    await seed_sources(factory)
    nothing = await doctor(factory, store)
    assert nothing["latency telemetry"].state is State.WARN
    assert "no items were first seen" in nothing["latency telemetry"].detail
    from trading_platform.news.doctor import Context, run_doctor

    stamp = datetime.now(UTC).replace(microsecond=0)
    await put(
        factory,
        store,
        "a",
        seen=stamp,
        published=stamp - timedelta(seconds=45),
    )
    async with factory() as session:
        checks = {
            c.name: c
            for c in await run_doctor(
                Context(session, store, CONFIG, None, datetime.now(UTC) + timedelta(minutes=1))
            )
        }
    check = checks["latency telemetry"]
    assert check.state is State.WARN  # two of the four legs cannot be measured yet
    assert "the slowest source's median is 45s" in check.detail
    assert "within the 2s target" in check.detail
    assert "persisted → WebSocket" in check.detail and "WebSocket → UI render" in check.detail
    assert "not measured here" in check.detail and "GET /news/latency" in check.detail


async def test_a_slow_write_is_called_over_the_target(
    factory: Factory, store: RawArtifactStore
) -> None:
    from trading_platform.news.doctor import Context, run_doctor

    await seed_sources(factory)
    # the collector saw it ten seconds before the row was written: far over the two-second target
    stamp = datetime.now(UTC).replace(microsecond=0)
    await put(
        factory,
        store,
        "slow",
        seen=stamp - timedelta(seconds=10),
        published=stamp - timedelta(seconds=12),
    )
    async with factory() as session:
        checks = {
            c.name: c
            for c in await run_doctor(
                Context(session, store, CONFIG, None, datetime.now(UTC) + timedelta(minutes=1))
            )
        }
    assert "OVER the 2s target" in checks["latency telemetry"].detail
