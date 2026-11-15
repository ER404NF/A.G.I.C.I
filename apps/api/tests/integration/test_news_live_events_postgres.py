"""Live delivery of new events on real PostgreSQL (M9.27, M9.39).

The rules under test: an event that already exists when the API starts is not announced; a new one
is announced once, in the order it was written, to every open socket, with the instruments it
concerns (linked directly or through an issuer, never through a retracted link); a row that
committed late with an older timestamp is still delivered once and one beyond the stated window is
not; a busy window is read page by page; a poll that fails is logged once and tried again; how long
each delivery waited is measured only when someone was listening; and the socket the browser
already has carries it.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from tests.integration.conftest import Factory
from tests.integration.test_news_entity_resolution_postgres import Registry, registry
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.user_events import UserEventHub
from trading_platform.core.clock import FrozenClock, SystemClock
from trading_platform.instruments.models import IssuerInstrumentLink
from trading_platform.news import live_events
from trading_platform.news.live_events import EventPublisher, LiveStats
from trading_platform.news.models import EventEntityLink, MarketEvent

COOKIE = "trading_session_dev"
URL = "/api/v1/ws/system"
OWNER = uuid.UUID(int=1)


async def add_event(
    factory: Factory,
    *,
    event_type: str = "EARNINGS",
    created_at: datetime | None = None,
    first_observed: datetime | None = None,
    event_time: datetime | None = None,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            MarketEvent(
                event_id=event_id,
                event_type=event_type,
                event_time=event_time,
                first_public_observed_at=first_observed or datetime.now(UTC),
                confidence="REPORTED",
                **({"created_at": created_at} if created_at else {}),
            )
        )
        await session.commit()
    return event_id


async def link(
    factory: Factory,
    event_id: uuid.UUID,
    *,
    issuer: uuid.UUID | None = None,
    instrument: uuid.UUID | None = None,
    retracted: bool = False,
) -> None:
    async with factory() as session:
        session.add(
            EventEntityLink(
                link_id=uuid.uuid4(),
                event_id=event_id,
                entity_type="ISSUER" if issuer else "INSTRUMENT",
                issuer_id=issuer,
                instrument_id=instrument,
                method="MANUAL_REVIEW",
                resolver_version="t",
                note="t",
                **(
                    {"retracted_at": datetime.now(UTC), "retraction_note": "wrong"}
                    if retracted
                    else {}
                ),
            )
        )
        await session.commit()


def publisher(factory: Factory, hub: UserEventHub, **kwargs):  # type: ignore[no-untyped-def]
    return EventPublisher(factory, hub, kwargs.pop("clock", SystemClock()), **kwargs)


def drain(subscription) -> list:  # type: ignore[no-untyped-def]
    queued = list(subscription._queue)  # noqa: SLF001
    subscription._queue.clear()  # noqa: SLF001
    return queued


# ---- what is announced ---------------------------------------------------------------------


async def test_an_event_that_already_exists_is_not_announced_and_a_new_one_is_announced_once(
    factory: Factory,
) -> None:
    await add_event(factory)  # there before the API started
    hub = UserEventHub()
    listener = hub.subscribe(OWNER)
    live = publisher(factory, hub)
    await live.prime()
    assert await live.poll_once() == []
    fresh = await add_event(factory, event_type="CENTRAL_BANK_RATE_DECISION")
    announced = await live.poll_once()
    assert [e.event_id for e in announced] == [fresh]
    assert await live.poll_once() == []  # once
    (envelope,) = drain(listener)
    assert envelope.type == "market_event.created"
    assert envelope.payload["event_id"] == str(fresh)
    assert envelope.payload["event_type"] == "CENTRAL_BANK_RATE_DECISION"
    assert set(envelope.payload) == {
        "event_id",
        "event_type",
        "first_observed_at",
        "persisted_at",
        "instrument_ids",
    }
    assert envelope.occurred_at.isoformat() == envelope.payload["persisted_at"]


async def test_without_a_prime_the_first_poll_still_announces_nothing_old(
    factory: Factory,
) -> None:
    await add_event(factory)
    hub = UserEventHub()
    live = publisher(factory, hub)
    assert await live.poll_once() == []  # the first poll learns what is there
    assert [e.event_type for e in await _after(live, factory)] == ["GEOPOLITICAL"]


async def _after(live: EventPublisher, factory: Factory):  # type: ignore[no-untyped-def]
    await add_event(factory, event_type="GEOPOLITICAL")
    return await live.poll_once()


async def test_the_message_names_the_instruments_the_event_concerns_and_never_a_retracted_tie(
    factory: Factory,
) -> None:
    ids: Registry = await registry(factory)
    hub = UserEventHub()
    listener = hub.subscribe(OWNER)
    live = publisher(factory, hub)
    await live.prime()
    event_id = await add_event(factory)
    await link(factory, event_id, instrument=ids.acme_stock)  # directly
    await link(factory, event_id, issuer=ids.target_issuer)  # through its issuer
    await link(factory, event_id, instrument=ids.cat_stock, retracted=True)  # a wrong tie
    await link(factory, event_id, issuer=ids.cat_issuer, retracted=True)
    await live.poll_once()
    (envelope,) = drain(listener)
    assert envelope.payload["instrument_ids"] == sorted(
        [str(ids.acme_stock), str(ids.target_stock)]
    )


async def test_an_issuer_reaches_only_the_instruments_it_issued_on_the_day_of_the_event(
    factory: Factory,
) -> None:
    ids = await registry(factory)
    async with factory() as session:
        await session.execute(
            update(IssuerInstrumentLink)
            .where(IssuerInstrumentLink.instrument_id == ids.target_stock)
            .values(valid_from=date(2030, 1, 1))
        )
        await session.commit()
    hub = UserEventHub()
    listener = hub.subscribe(OWNER)
    live = publisher(factory, hub)
    await live.prime()
    event_id = await add_event(factory, event_time=datetime(2026, 6, 1, tzinfo=UTC))
    await link(factory, event_id, issuer=ids.target_issuer)
    await live.poll_once()
    (envelope,) = drain(listener)
    assert envelope.payload["instrument_ids"] == []  # not issued yet that day


async def test_events_are_announced_in_the_order_they_were_written(factory: Factory) -> None:
    hub = UserEventHub()
    listener = hub.subscribe(OWNER)
    live = publisher(factory, hub)
    await live.prime()
    now = datetime.now(UTC)
    # inserted out of order, written (created_at) in the order c, a, b
    b = await add_event(factory, created_at=now - timedelta(seconds=1))
    c = await add_event(factory, created_at=now - timedelta(seconds=3))
    a = await add_event(factory, created_at=now - timedelta(seconds=2))
    announced = await live.poll_once()
    assert [e.event_id for e in announced] == [c, a, b]
    assert [m.payload["event_id"] for m in drain(listener)] == [str(c), str(a), str(b)]


# ---- late commits and busy windows ---------------------------------------------------------


async def test_a_row_committed_late_with_an_older_timestamp_is_delivered_once_in_the_window(
    factory: Factory,
) -> None:
    hub = UserEventHub()
    live = publisher(factory, hub)
    await live.prime()
    now = datetime.now(UTC)
    await add_event(factory, created_at=now)
    assert len(await live.poll_once()) == 1
    # a transaction that began 30 seconds ago commits only now: older than what was just seen
    late = await add_event(factory, created_at=now - timedelta(seconds=30))
    assert [e.event_id for e in await live.poll_once()] == [late]
    assert await live.poll_once() == []  # and only once


async def test_a_row_that_committed_beyond_the_stated_window_is_not_pushed(
    factory: Factory,
) -> None:
    hub = UserEventHub()
    live = publisher(factory, hub, overlap=timedelta(minutes=2))
    await live.prime()
    now = datetime.now(UTC)
    await add_event(factory, created_at=now)
    await live.poll_once()
    stale = await add_event(factory, created_at=now - timedelta(minutes=10))
    assert stale not in [e.event_id for e in await live.poll_once()]  # the documented limit


async def test_a_busy_window_is_read_page_by_page_without_loss_or_repeat(
    factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_events, "BATCH", 2)
    hub = UserEventHub()
    live = publisher(factory, hub)
    await live.prime()
    now = datetime.now(UTC)
    written = [
        await add_event(factory, created_at=now + timedelta(milliseconds=n)) for n in range(7)
    ]
    announced = [e.event_id for e in await live.poll_once()]
    assert announced == written
    assert await live.poll_once() == []
    # events with the very same write time are told apart by id, so none is dropped at a page edge
    same = [await add_event(factory, created_at=now + timedelta(seconds=1)) for _ in range(5)]
    assert sorted(e.event_id for e in await live.poll_once()) == sorted(same)


async def test_what_was_seen_long_ago_is_forgotten_so_memory_does_not_grow(
    factory: Factory,
) -> None:
    hub = UserEventHub()
    live = publisher(factory, hub, overlap=timedelta(seconds=1))
    await live.prime()
    now = datetime.now(UTC)
    await add_event(factory, created_at=now - timedelta(seconds=0))
    await live.poll_once()
    assert len(live._seen) == 1  # noqa: SLF001
    await add_event(factory, created_at=now + timedelta(seconds=10))
    await live.poll_once()
    assert len(live._seen) == 1  # noqa: SLF001 - the first is far behind the newest now


# ---- measuring the leg ---------------------------------------------------------------------


async def test_the_delay_is_measured_only_when_someone_is_listening(factory: Factory) -> None:
    hub = UserEventHub()
    stats = LiveStats()
    stamp = datetime.now(UTC).replace(microsecond=0)
    clock = FrozenClock(stamp - timedelta(seconds=5))
    live = publisher(factory, hub, clock=clock, stats=stats)
    await live.prime()
    await add_event(factory, created_at=stamp)
    clock.set(stamp + timedelta(milliseconds=400))
    await live.poll_once()  # nobody connected: delivered to no one
    assert stats.snapshot().count == 0
    listener = hub.subscribe(OWNER)
    await add_event(factory, created_at=stamp + timedelta(seconds=1))
    clock.set(stamp + timedelta(seconds=1, milliseconds=700))
    await live.poll_once()
    snapshot = stats.snapshot()
    assert snapshot.count == 1 and snapshot.p50_seconds == pytest.approx(0.7, abs=1e-6)
    listener.close()


# ---- the loop ------------------------------------------------------------------------------


async def test_the_loop_delivers_events_and_stops_when_told(factory: Factory) -> None:
    hub = UserEventHub()
    listener = hub.subscribe(OWNER)
    live = publisher(factory, hub, poll_seconds=0.05)
    stop = asyncio.Event()
    task = asyncio.create_task(live.run(stop))
    await asyncio.sleep(0.2)  # primed
    fresh = await add_event(factory)
    message = await asyncio.wait_for(listener.next(), timeout=5)
    assert message is not None and message.payload["event_id"] == str(fresh)
    stop.set()
    await asyncio.wait_for(task, timeout=5)


async def test_a_failing_poll_is_logged_once_per_streak_and_tried_again(
    factory: Factory, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    hub = UserEventHub()
    listener = hub.subscribe(OWNER)
    live = publisher(factory, hub, poll_seconds=0.02)
    await live.prime()
    real = live.poll_once
    calls = {"n": 0}
    failed_thrice = asyncio.Event()

    async def flaky():  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] <= 3:
            raise RuntimeError("the database went away")
        failed_thrice.set()
        return await real()

    monkeypatch.setattr(live, "poll_once", flaky)
    stop = asyncio.Event()
    with caplog.at_level(logging.INFO, logger="trading_platform.news.live_events"):
        task = asyncio.create_task(live.run(stop))
        await asyncio.wait_for(failed_thrice.wait(), timeout=5)
        fresh = await add_event(factory)
        message = await asyncio.wait_for(listener.next(), timeout=5)
        stop.set()
        await asyncio.wait_for(task, timeout=5)
    assert message is not None and message.payload["event_id"] == str(fresh)
    failures = [r for r in caplog.records if "polling failed" in r.getMessage()]
    assert len(failures) == 1  # three failures in a row, one line
    assert any("recovered" in r.getMessage() for r in caplog.records)


# ---- the socket the browser already has ---------------------------------------------------


async def test_a_new_event_reaches_the_open_system_socket_and_only_a_signed_in_one(
    factory: Factory,
    settings_factory,  # type: ignore[no-untyped-def]
) -> None:
    app, _repo, _, _ = build_auth_app(
        settings_factory,
        session_cookie_name=COOKIE,
        session_cookie_secure=False,
        app_frontend_origin="http://localhost:5173",
    )
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
            ).status_code
            == 200
        )
        live = publisher(factory, app.state.user_event_hub)
        await live.prime()
        with client.websocket_connect(URL) as ws:
            assert ws.receive_json()["type"] == "system.hello"
            fresh = await add_event(factory, event_type="LABOR_RELEASE")
            assert [e.event_id for e in await live.poll_once()] == [fresh]
            message = ws.receive_json()
    assert message["type"] == "market_event.created"
    assert message["payload"]["event_id"] == str(fresh)
    assert message["payload"]["event_type"] == "LABOR_RELEASE"
    # a socket that was never authenticated is refused before it can hear anything
    app2, _, _, _ = build_auth_app(
        settings_factory,
        session_cookie_name=COOKIE,
        session_cookie_secure=False,
        app_frontend_origin="http://localhost:5173",
    )
    with TestClient(app2) as anonymous, pytest.raises(Exception):  # noqa: B017, PT011
        with anonymous.websocket_connect(URL):
            pass


# ---- the wiring ----------------------------------------------------------------------------


def test_the_app_starts_the_publisher_when_asked_and_stops_it_with_the_app(
    settings_factory,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    from trading_platform import main

    events: list[str] = []

    class Fake:
        def __init__(self, factory, hub, clock, *, poll_seconds, stats):  # type: ignore[no-untyped-def]
            events.append(f"built {poll_seconds}")
            self.stats = stats

        async def run(self, stop: asyncio.Event) -> None:
            events.append("running")
            try:
                await stop.wait()
                events.append("stopped when asked")
            except asyncio.CancelledError:
                events.append("cancelled")
                raise

    monkeypatch.setattr(main, "EventPublisher", Fake)
    off = main.create_app(settings_factory(news_live_event_poll_seconds=0))
    with TestClient(off):
        assert off.state.live_event_stats is None
    assert events == []  # switched off: nothing started
    on = main.create_app(settings_factory(news_live_event_poll_seconds=0.25))
    with TestClient(on):
        assert isinstance(on.state.live_event_stats, LiveStats)
        time.sleep(0.3)  # let the task take its first step
    assert events == ["built 0.25", "running", "stopped when asked"]  # asked, not cancelled
