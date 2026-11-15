"""Replay on real PostgreSQL (M9.28, M9.18, M9.14): events in the order this system knew them.

The rules under test: the order is total and stable; each entry carries what was known AT THAT
MOMENT (a later retraction does not rewrite an earlier entry); a link a person added later is its
own entry; paging neither repeats nor skips; and, the strongest check, folding any prefix of the
stream gives exactly what the point-in-time reads show for that moment.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_normalize_postgres import (
    ACC_K,
    ACC_Q1,
    ACC_Q2,
    ACCEPTED,
    SEEN_AFTER,
    load_world,
)
from tests.integration.test_news_filing_events_postgres import add_instruments, bridge
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.corrections import record_status
from trading_platform.news.filing_events import event_id_for
from trading_platform.news.link_corrections import add_link, links_of, retract_link
from trading_platform.news.models import NewsItem

SOON = datetime(2027, 6, 1, tzinfo=UTC)


def knowable(accession: str) -> datetime:
    return ACCEPTED[accession] + SEEN_AFTER


def z(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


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
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


async def story(factory: Factory, store: RawArtifactStore) -> dict[str, Any]:
    """Three filings, then: the second is retracted by a person, an instrument is linked to the
    third by hand, and the issuer link of the first is retracted. Each at its own moment."""

    issuer_id = await load_world(factory, store)
    # an instrument the issuer only had from 2030: no exact rule links it to a filing in 2026-27
    (instrument_id,) = await add_instruments(factory, issuer_id, (date(2030, 1, 1), None))
    await bridge(factory, store, now=SOON)
    times = {
        "retracted": SOON + timedelta(days=1),
        "linked": SOON + timedelta(days=2),
        "unlinked": SOON + timedelta(days=3),
    }
    async with factory() as session:
        news_id = (
            await session.execute(select(NewsItem.news_id).where(NewsItem.source_item_id == ACC_Q2))
        ).scalar_one()
        await record_status(
            session,
            news_id,
            "RETRACTED",
            note="The SEC withdrew it.",
            observed_at=times["retracted"],
        )
        await add_link(
            session,
            event_id_for(ACC_K),
            instrument_id=instrument_id,
            note="Checked by hand.",
            now=times["linked"],
        )
        (first_issuer_link,) = [
            v for v in await links_of(session, event_id_for(ACC_Q1)) if v.entity_type == "ISSUER"
        ]
        await retract_link(
            session, first_issuer_link.link_id, note="Wrong CIK mapping.", now=times["unlinked"]
        )
        await session.commit()
    return {"times": times, "issuer_id": issuer_id, "instrument_id": instrument_id}


def entries(api: TestClient, query: str = "") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    path = f"/api/v1/replay?limit=500{query}"
    while True:
        body = api.get(path).json()
        out += body["entries"]
        if body["next_cursor"] is None:
            return out
        path = f"/api/v1/replay?limit=500{query}&cursor={body['next_cursor']}"


async def test_the_stream_is_in_the_order_the_system_came_to_know_each_thing(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    world = await story(factory, store)
    with api:
        stream = entries(api)
    kinds = [(e["kind"], e["available_at"][:19]) for e in stream]
    assert [k for k, _ in kinds] == [
        "EVENT_KNOWN",  # the first 10-Q
        "EVENT_KNOWN",  # the second 10-Q
        "EVENT_KNOWN",  # the 10-K
        "EVENT_UPDATED",  # the second 10-Q retracted
        "LINK_ADDED",  # the instrument tied to the 10-K by hand
        "LINK_RETRACTED",  # the first 10-Q's issuer link withdrawn
    ]
    times = [e["available_at"] for e in stream]
    assert times == sorted(times)
    assert stream[0]["available_at"].startswith(z(knowable(ACC_Q1))[:19])
    assert stream[3]["available_at"].startswith(z(world["times"]["retracted"])[:19])
    assert stream[4]["available_at"].startswith(z(world["times"]["linked"])[:19])
    assert stream[5]["available_at"].startswith(z(world["times"]["unlinked"])[:19])


async def test_each_entry_carries_what_was_known_then_not_what_is_known_now(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await story(factory, store)
    with api:
        stream = entries(api)
    second_known = next(
        e
        for e in stream
        if e["kind"] == "EVENT_KNOWN" and e["event_id"] == str(event_id_for(ACC_Q2))
    )
    # known as an ordinary filing: the later retraction does not rewrite this entry
    assert second_known["headline"] == "Apple Inc. filed 10-Q"
    assert second_known["source_status"] == "ACTIVE"
    update = next(e for e in stream if e["kind"] == "EVENT_UPDATED")
    assert (update["status"], update["basis"], update["note"], update["revision_number"]) == (
        "RETRACTED",
        "OPERATOR",
        "The SEC withdrew it.",
        2,
    )
    assert update["headline"] == "Apple Inc. filed 10-Q"  # a retraction keeps the original text
    # the 10-K's entry lists the company (an exact link) but not the instrument a person added later
    tenk = next(
        e
        for e in stream
        if e["kind"] == "EVENT_KNOWN" and e["event_id"] == str(event_id_for(ACC_K))
    )
    assert [(x["entity_type"], x["method"]) for x in tenk["entities"]] == [
        ("ISSUER", "EXPLICIT_SOURCE_ID")
    ]
    added = next(e for e in stream if e["kind"] == "LINK_ADDED")
    assert (
        added["link"]["method"] == "MANUAL_REVIEW" and added["link"]["note"] == "Checked by hand."
    )
    retracted = next(e for e in stream if e["kind"] == "LINK_RETRACTED")
    assert retracted["retraction_note"] == "Wrong CIK mapping."
    assert retracted["event_id"] == str(event_id_for(ACC_Q1))
    # and the first filing's own entry still shows the link that was believed when it became known
    first = next(
        e
        for e in stream
        if e["kind"] == "EVENT_KNOWN" and e["event_id"] == str(event_id_for(ACC_Q1))
    )
    assert [x["entity_type"] for x in first["entities"]] == ["ISSUER"]


async def test_a_prefix_of_the_stream_gives_exactly_the_point_in_time_reads(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await story(factory, store)
    with api:
        stream = entries(api)
        moments = sorted({e["available_at"] for e in stream})
        checked = 0
        for moment in moments:
            for shift in (timedelta(seconds=-1), timedelta(0)):
                at = datetime.fromisoformat(moment) + shift
                folded = fold(stream, at)
                read = api.get(f"/api/v1/events?limit=100&as_of={z(at)}").json()["events"]
                expected = {
                    e["event_id"]: (
                        e["source_status"],
                        frozenset(
                            (x["entity_type"], x["issuer_id"], x["instrument_id"], x["method"])
                            for x in e["entities"]
                        ),
                    )
                    for e in read
                }
                assert folded == expected, f"the stream and the point-in-time read differ at {at}"
                checked += 1
    assert checked == 2 * len(moments) and checked >= 10


def fold(stream: list[dict[str, Any]], at: datetime) -> dict[str, Any]:
    """The state after reading the stream up to ``at``: what each event looked like then."""

    state: dict[str, dict[str, Any]] = {}
    for e in stream:
        if datetime.fromisoformat(e["available_at"]) > at:
            break
        event_id = e["event_id"]
        if e["kind"] == "EVENT_KNOWN":
            state[event_id] = {
                "status": e["source_status"],
                "links": {
                    x["link_id"]: (
                        x["entity_type"],
                        x["issuer_id"],
                        x["instrument_id"],
                        x["method"],
                    )
                    for x in e["entities"]
                },
            }
        elif e["kind"] == "EVENT_UPDATED":
            state[event_id]["status"] = e["status"]
        elif e["kind"] == "LINK_ADDED":
            x = e["link"]
            state[event_id]["links"][x["link_id"]] = (
                x["entity_type"],
                x["issuer_id"],
                x["instrument_id"],
                x["method"],
            )
        else:
            state[event_id]["links"].pop(e["link"]["link_id"], None)
    return {k: (v["status"], frozenset(v["links"].values())) for k, v in state.items()}


async def test_paging_neither_repeats_nor_skips_and_a_reader_can_resume(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await story(factory, store)
    with api:
        full = entries(api)
        paged: list[dict[str, Any]] = []
        path = "/api/v1/replay?limit=2"
        pages = 0
        while True:
            body = api.get(path).json()
            paged += body["entries"]
            pages += 1
            assert len(body["entries"]) <= 2
            if body["next_cursor"] is None:
                break
            path = f"/api/v1/replay?limit=2&cursor={body['next_cursor']}"
        windowed = entries(
            api, f"&from={z(knowable(ACC_Q2))}&to={z(knowable(ACC_Q2) + timedelta(days=400))}"
        )
    assert paged == full and pages == 3  # six entries, two at a time
    with api:
        edge = entries(api, f"&to={z(knowable(ACC_Q2))}")
    # a window includes both of its ends: the second filing became known exactly at `to`
    assert [e["event_id"] for e in edge if e["kind"] == "EVENT_KNOWN"] == [
        str(event_id_for(ACC_Q1)),
        str(event_id_for(ACC_Q2)),
    ]
    assert [e["kind"] for e in windowed][:2] == ["EVENT_KNOWN", "EVENT_KNOWN"]
    assert (
        all(knowable(ACC_Q2) <= datetime.fromisoformat(e["available_at"]) for e in windowed)
        and len(windowed) == len(full) - 1
    )  # the first filing is before the window


async def test_things_known_at_the_same_instant_come_in_a_fixed_order(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await story(factory, store)
    same = SOON + timedelta(days=9)
    async with factory() as session:
        event = event_id_for(ACC_Q1)
        issuer_id = (await links_of(session, event))[0].entity_id
        # a retraction and an addition of a link at one and the same instant, and an update too
        await retract_link(
            session,
            (await links_of(session, event_id_for(ACC_K)))[0].link_id,
            note="same moment",
            now=same,
        )
        news_id = (
            await session.execute(select(NewsItem.news_id).where(NewsItem.source_item_id == ACC_K))
        ).scalar_one()
        await record_status(session, news_id, "CORRECTED", note="same moment", observed_at=same)
        await add_link(
            session, event_id_for(ACC_K), issuer_id=issuer_id, note="same moment", now=same
        )
        await session.commit()
    with api:
        stream = entries(api)
    at_that_moment = [e["kind"] for e in stream if e["available_at"].startswith(z(same)[:19])]
    # by kind: update, then link added, then link retracted (known would come before all of them)
    assert at_that_moment == ["EVENT_UPDATED", "LINK_ADDED", "LINK_RETRACTED"]
    with api:
        again = entries(api)
        # a reader that stops between two entries of one instant resumes at the right one
        one_by_one: list[dict[str, Any]] = []
        path = "/api/v1/replay?limit=1"
        while True:
            body = api.get(path).json()
            one_by_one += body["entries"]
            if body["next_cursor"] is None:
                break
            path = f"/api/v1/replay?limit=1&cursor={body['next_cursor']}"
    assert [e["kind"] for e in again] == [e["kind"] for e in stream]  # the same every time
    assert one_by_one == stream


async def test_an_event_known_after_a_later_version_has_that_version_in_its_entry_not_an_update(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
    from trading_platform.news.models import MarketEvent, MarketEventNews, NewsSource

    async with factory() as session:
        session.add(NewsSource(source_id="wire", display_name="A wire", authority_class="OTHER"))
        await session.flush()
        for minutes, title in ((0, "Draft headline"), (10, "Final headline")):
            result = await observe_item(
                session,
                store,
                "wire",
                IncomingItem(title=title, source_item_id="w-1"),
                Fetch("https://wire.example/x", SOON + timedelta(minutes=minutes), 200, b"<x/>"),
            )
        event_id = uuid.uuid4()
        session.add(
            MarketEvent(
                event_id=event_id,
                event_type="OTHER",
                first_public_observed_at=SOON + timedelta(minutes=20),  # after both versions
                confidence="REPORTED",
                primary_source_news_id=result.news_id,
            )
        )
        await session.flush()
        session.add(MarketEventNews(event_id=event_id, news_id=result.news_id))
        await session.commit()
    with api:
        stream = entries(api)
    assert [(e["kind"], e["headline"]) for e in stream] == [("EVENT_KNOWN", "Final headline")]
    assert stream[0]["source_status"] == "UPDATED"  # the second version had been seen by then


async def test_an_empty_world_and_bad_requests(api: TestClient) -> None:
    with api:
        empty = api.get("/api/v1/replay").json()
        no_zone = api.get("/api/v1/replay?from=2027-01-01T00:00:00")
        backwards = api.get("/api/v1/replay?from=2027-02-01T00:00:00Z&to=2027-01-01T00:00:00Z")
        bad_cursor = api.get("/api/v1/replay?cursor=nope")
        tampered = api.get(
            "/api/v1/replay?cursor=" + "WyIyMDI3LTAxLTAxVDAwOjAwOjAwKzAwOjAwIiwgOSwgInIiXQ"
        )
        too_many = api.get("/api/v1/replay?limit=501")
    assert empty["entries"] == [] and empty["next_cursor"] is None and "bulk" in empty["note"]
    assert no_zone.status_code == backwards.status_code == 422
    assert bad_cursor.status_code == tampered.status_code == too_many.status_code == 422


async def test_the_stream_needs_the_owner(
    settings_factory,
    factory: Factory,  # type: ignore[no-untyped-def]
) -> None:
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/v1/replay").status_code == 401
