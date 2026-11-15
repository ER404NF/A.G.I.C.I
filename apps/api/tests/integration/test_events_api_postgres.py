"""The events API on real PostgreSQL (M9.36): the feed, one event, its items, instrument events.

The world is the three-filing story of the M8 tests, bridged into events (see
``test_news_filing_events_postgres``). The hard rule is point in time (M9.14): a read "as of" a
moment sees only the events, items, versions and links that existed then, and the bridge having run
long afterwards must not make any of it late.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from pathlib import Path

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
from tests.integration.test_news_filing_events_postgres import BRIDGED_AT, add_instruments, bridge
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.fundamentals.events import sync_filing_events
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import RegulatoryFiling
from trading_platform.instruments.models import InstrumentRedirect
from trading_platform.news.filing_events import event_id_for
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.models import EventEntityLink, MarketEvent, MarketEventNews, NewsSource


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


async def world(factory: Factory, store: RawArtifactStore) -> uuid.UUID:
    issuer_id = await load_world(factory, store)
    await bridge(factory, store)
    return issuer_id


async def test_the_feed_is_newest_first_with_headline_companies_and_how_we_know(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    with api:
        body = api.get("/api/v1/events").json()
    assert [e["headline"] for e in body["events"]] == [
        "Apple Inc. filed 10-K",
        "Apple Inc. filed 10-Q",
        "Apple Inc. filed 10-Q",
    ]
    newest = body["events"][0]
    assert (
        newest["event_type"] == "REGULATORY_FILING" and newest["confidence"] == "STRUCTURED_PRIMARY"
    )
    assert newest["event_time"].startswith("2027-02-20T21:00")
    assert newest["first_public_observed_at"].startswith("2027-02-20T21:00:30")
    assert newest["source_count"] == 1 and newest["status"] == "ACTIVE"
    assert [
        (e["entity_type"], e["issuer_id"], e["method"], e["matched_value"])
        for e in newest["entities"]
    ] == [("ISSUER", str(issuer_id), "EXPLICIT_SOURCE_ID", "CIK 0000320193")]
    assert newest["entities"][0]["name"] == "Apple Inc."
    # who published the primary item and where it lives
    assert newest["source_name"] == "SEC filings"
    assert newest["source_url"] is not None and newest["source_url"].startswith(
        "https://www.sec.gov/"
    )
    assert body["next_cursor"] is None and body["as_of"] is None


async def test_filters_and_bad_input(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    (instrument_id,) = await add_instruments(factory, issuer_id, (date(2026, 6, 1), None))
    await bridge(factory, store, now=BRIDGED_AT + timedelta(days=1))  # links to what now exists
    with api:
        by_type = api.get("/api/v1/events?event_type=REGULATORY_FILING").json()["events"]
        other_type = api.get("/api/v1/events?event_type=EARNINGS").json()["events"]
        by_issuer = api.get(f"/api/v1/events?issuer_id={issuer_id}").json()["events"]
        by_instrument = api.get(f"/api/v1/events?instrument_id={instrument_id}").json()["events"]
        stranger = api.get(f"/api/v1/events?issuer_id={uuid.uuid4()}").json()["events"]
        ranged = api.get(
            f"/api/v1/events?observed_from={z(knowable(ACC_Q2))}&observed_to={z(knowable(ACC_Q2))}"
        ).json()["events"]
        unknown = api.get("/api/v1/events?event_type=WORLD_ENDS")
        no_zone = api.get("/api/v1/events?as_of=2027-01-01T00:00:00")
        backwards = api.get(
            f"/api/v1/events?observed_from={z(knowable(ACC_K))}&observed_to={z(knowable(ACC_Q1))}"
        )
        bad_cursor = api.get("/api/v1/events?cursor=not-a-cursor")
        too_many = api.get("/api/v1/events?limit=101")
    assert len(by_type) == len(by_issuer) == 3 and other_type == [] and stranger == []
    assert [e["headline"] for e in ranged] == ["Apple Inc. filed 10-Q"]
    assert len(by_instrument) == 2  # linked to the instrument only from 2026-06-01: not Q1
    assert unknown.status_code == no_zone.status_code == backwards.status_code == 422
    assert bad_cursor.status_code == too_many.status_code == 422


async def test_a_read_as_of_a_moment_sees_only_the_events_first_public_by_then(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)  # the bridge ran long after: that must not make anything late
    second = event_id_for(ACC_Q2)
    with api:
        before_all = api.get(f"/api/v1/events?as_of={z(knowable(ACC_Q1) - timedelta(seconds=1))}")
        between = api.get(f"/api/v1/events?as_of={z(knowable(ACC_Q2))}").json()["events"]
        hidden_detail = api.get(
            f"/api/v1/events/{second}?as_of={z(knowable(ACC_Q2) - timedelta(seconds=1))}"
        )
        shown_detail = api.get(f"/api/v1/events/{second}?as_of={z(knowable(ACC_Q2))}")
        hidden_sources = api.get(f"/api/v1/events/{second}/sources?as_of={z(knowable(ACC_Q1))}")
    assert before_all.json()["events"] == []
    assert len(between) == 2
    assert hidden_detail.status_code == 404 and hidden_sources.status_code == 404
    assert shown_detail.status_code == 200 and shown_detail.json()["as_of"].startswith("2026-08-05")


async def test_a_past_view_shows_the_version_of_the_item_that_existed_then(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    async with factory() as session:  # the regulator corrects the 10-K's items, long after
        filing = (
            await session.execute(
                select(RegulatoryFiling).where(RegulatoryFiling.source_filing_id == ACC_K)
            )
        ).scalar_one()
        filing.items = "5.02"
        await sync_filing_events(session, issuer_id)
        await session.commit()
    corrected_at = BRIDGED_AT + timedelta(days=3)
    await bridge(factory, store, now=corrected_at)
    event_id = event_id_for(ACC_K)
    after_filing = z(knowable(ACC_K) + timedelta(hours=1))
    with api:
        then = api.get(f"/api/v1/events/{event_id}/sources?as_of={after_filing}").json()
        now = api.get(f"/api/v1/events/{event_id}/sources").json()
    assert [
        (s["is_primary"], s["item"]["summary"], s["item"]["current_revision"])
        for s in then["sources"]
    ] == [(True, None, 1)]
    assert [
        (s["is_primary"], s["item"]["summary"], s["item"]["current_revision"])
        for s in now["sources"]
    ] == [(True, "Items: 5.02", 2)]
    assert now["sources"][0]["item"]["source_name"] == "SEC filings"
    assert now["sources"][0]["item"]["is_official"] is True
    assert "not independent confirmation" in now["note"]


async def test_an_item_published_later_about_the_event_is_not_in_an_earlier_view(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    event_id = event_id_for(ACC_Q2)
    later = knowable(ACC_Q2) + timedelta(hours=3)
    async with factory() as session:
        session.add(
            NewsSource(source_id="wire", display_name="A wire", authority_class="NEWS_PUBLISHER")
        )
        await session.flush()
        result = await observe_item(
            session,
            store,
            "wire",
            IncomingItem(title="Apple files quarterly report", source_item_id="w-1"),
            Fetch("https://wire.example/feed", later, 200, b"<x/>"),
        )
        session.add(MarketEventNews(event_id=event_id, news_id=result.news_id))
        await session.commit()
    with api:
        early = api.get(f"/api/v1/events/{event_id}?as_of={z(later - timedelta(minutes=1))}").json()
        now = api.get(f"/api/v1/events/{event_id}").json()
        early_sources = api.get(
            f"/api/v1/events/{event_id}/sources?as_of={z(later - timedelta(minutes=1))}"
        ).json()
        all_sources = api.get(f"/api/v1/events/{event_id}/sources").json()
    assert early["event"]["source_count"] == 1 and now["event"]["source_count"] == 2
    assert [s["item"]["source_id"] for s in early_sources["sources"]] == ["sec_filings"]
    assert [(s["item"]["source_id"], s["is_primary"]) for s in all_sources["sources"]] == [
        ("sec_filings", True),
        ("wire", False),
    ]
    # the headline is the primary item's, whatever else has been published since
    assert early["event"]["headline"] == now["event"]["headline"] == "Apple Inc. filed 10-Q"


async def test_a_link_a_person_made_later_is_not_part_of_an_earlier_view(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    # an instrument the issuer only had from 2030: no exact rule links it to a 2026 event
    (instrument_id,) = await add_instruments(factory, issuer_id, (date(2030, 1, 1), None))
    await bridge(factory, store, now=BRIDGED_AT + timedelta(days=1))
    event_id = event_id_for(ACC_Q2)
    reviewed_at = BRIDGED_AT + timedelta(days=5)
    async with factory() as session:
        link = EventEntityLink(
            link_id=uuid.uuid4(),
            event_id=event_id,
            entity_type="INSTRUMENT",
            instrument_id=instrument_id,
            method="MANUAL_REVIEW",
            matched_value="checked by hand",
            resolver_version="test",
            created_at=reviewed_at,
        )
        session.add(link)
        await session.commit()
    after_event = z(knowable(ACC_Q2) + timedelta(days=1))
    with api:
        early = api.get(f"/api/v1/events/{event_id}?as_of={after_event}").json()["event"]
        late = api.get(f"/api/v1/events/{event_id}?as_of={z(reviewed_at)}").json()["event"]
    # the issuer link (an exact rule over data the event carried) is as old as the event;
    # the person's link is as old as the row, so an earlier view cannot have it
    assert {e["method"] for e in early["entities"]} == {"EXPLICIT_SOURCE_ID"}
    assert {e["method"] for e in late["entities"]} == {"EXPLICIT_SOURCE_ID", "MANUAL_REVIEW"}


async def test_an_event_says_whether_its_item_was_later_retracted_as_of_the_view(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    from trading_platform.news.corrections import record_status
    from trading_platform.news.models import NewsItem

    await world(factory, store)
    event_id = event_id_for(ACC_Q2)
    retracted_at = BRIDGED_AT + timedelta(days=1)
    async with factory() as session:
        news_id = (
            await session.execute(select(NewsItem.news_id).where(NewsItem.source_item_id == ACC_Q2))
        ).scalar_one()
        await record_status(
            session, news_id, "RETRACTED", note="The SEC withdrew it.", observed_at=retracted_at
        )
        await session.commit()
    with api:
        before = api.get(
            f"/api/v1/events/{event_id}?as_of={z(retracted_at - timedelta(seconds=1))}"
        )
        after = api.get(f"/api/v1/events/{event_id}?as_of={z(retracted_at)}")
        listed = api.get("/api/v1/events").json()["events"]
    assert before.json()["event"]["source_status"] == "ACTIVE"  # believed then
    assert after.json()["event"]["source_status"] == "RETRACTED"
    by_id = {e["event_id"]: e for e in listed}
    assert by_id[str(event_id)]["source_status"] == "RETRACTED"
    assert by_id[str(event_id_for(ACC_Q1))]["source_status"] == "ACTIVE"
    # the event itself is still there, with its original headline
    assert by_id[str(event_id)]["headline"] == "Apple Inc. filed 10-Q"


async def test_an_instruments_events_are_its_own_and_its_issuers_that_day(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    one, two = await add_instruments(
        factory, issuer_id, (date(2026, 6, 1), None), (date(2026, 6, 1), None)
    )
    await bridge(factory, store, now=BRIDGED_AT + timedelta(days=1))
    with api:
        first = api.get(f"/api/v1/instruments/{one}/events").json()
        second = api.get(f"/api/v1/instruments/{two}/events").json()
        early = api.get(
            f"/api/v1/instruments/{one}/events?as_of={z(knowable(ACC_Q2) + timedelta(days=1))}"
        ).json()
        nothing = api.get(f"/api/v1/instruments/{uuid.uuid4()}/events")
    # two instruments valid from June: the issuer-level events (Q2, K) belong to both, as ISSUER
    # scope, and Q1 (May, before either existed) belongs to neither
    for body in (first, second):
        assert [e["headline"] for e in body["events"]] == [
            "Apple Inc. filed 10-K",
            "Apple Inc. filed 10-Q",
        ]
        assert {e["scope"] for e in body["events"]} == {"ISSUER"}
        assert body["redirected_from"] is None
    assert first["instrument_id"] == str(one)
    assert [e["headline"] for e in early["events"]] == ["Apple Inc. filed 10-Q"]
    assert nothing.status_code == 404


async def test_an_instrument_that_stopped_being_the_issuers_does_not_get_later_events(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    # the issuer's only instrument until the end of June 2026, then none: Q1 (May) is its,
    # Q2 (August) and the 10-K (2027) are the issuer's but no longer this instrument's
    (instrument_id,) = await add_instruments(
        factory, issuer_id, (date(2026, 1, 1), date(2026, 6, 30))
    )
    await bridge(factory, store)
    with api:
        body = api.get(f"/api/v1/instruments/{instrument_id}/events").json()
        everything = api.get("/api/v1/events").json()
    assert [(e["headline"], e["scope"]) for e in body["events"]] == [
        ("Apple Inc. filed 10-Q", "INSTRUMENT")
    ]
    assert body["events"][0]["event_time"].startswith("2026-05-05")
    assert len(everything["events"]) == 3


async def test_a_single_instrument_owns_its_events_and_a_retired_id_still_finds_them(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    (instrument_id,) = await add_instruments(factory, issuer_id, (date(2026, 6, 1), None))
    await bridge(factory, store)
    retired = uuid.uuid4()
    async with factory() as session:
        session.add(
            InstrumentRedirect(
                old_instrument_id=retired, new_instrument_id=instrument_id, reason="merged"
            )
        )
        await session.commit()
    with api:
        direct = api.get(f"/api/v1/instruments/{instrument_id}/events").json()
        via_old = api.get(f"/api/v1/instruments/{retired}/events").json()
    assert {e["scope"] for e in direct["events"]} == {"INSTRUMENT"} and len(direct["events"]) == 2
    assert via_old["instrument_id"] == str(instrument_id)
    assert via_old["redirected_from"] == str(retired)
    assert [e["event_id"] for e in via_old["events"]] == [e["event_id"] for e in direct["events"]]


async def test_cursor_paging_neither_repeats_nor_skips(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    with api:
        first = api.get("/api/v1/events?limit=1").json()
        # the feed gains an event while we are reading it
        async with factory() as session:
            session.add(
                MarketEvent(
                    event_id=uuid.uuid4(),
                    event_type="OTHER",
                    event_time=None,
                    first_public_observed_at=BRIDGED_AT,
                    confidence="REPORTED",
                )
            )
            await session.commit()
        second = api.get(f"/api/v1/events?limit=1&cursor={first['next_cursor']}").json()
        third = api.get(f"/api/v1/events?limit=1&cursor={second['next_cursor']}").json()
    seen = [e["headline"] for page in (first, second, third) for e in page["events"]]
    assert seen == ["Apple Inc. filed 10-K", "Apple Inc. filed 10-Q", "Apple Inc. filed 10-Q"]
    assert third["next_cursor"] is None  # the end: the event that arrived is newer than the cursor


async def test_the_routes_need_the_owner(
    settings_factory,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    anonymous = TestClient(app)
    with anonymous:
        for path in (
            "/api/v1/events",
            f"/api/v1/events/{uuid.uuid4()}",
            f"/api/v1/events/{uuid.uuid4()}/sources",
            f"/api/v1/instruments/{uuid.uuid4()}/events",
        ):
            assert anonymous.get(path).status_code == 401, path
