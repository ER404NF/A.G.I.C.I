"""The News feed's filters by instrument, watchlist, event type, market and country (M9.26), on real
PostgreSQL.

The rules under test: an item has a company, an instrument or a market only through the event it is
the primary source of, so it is in these views only if it is one (an untyped item never is); the
ties are the ones the instrument page uses (a link to the instrument, or to an issuer that issued it
on the day); every filter is a point-in-time view when asked "as of" (a link made later is not there
earlier, a retracted one is there before its retraction); a watchlist is the owner's own; and what
is not valid is refused rather than ignored.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from tests.integration.conftest import Factory
from tests.integration.test_news_entity_resolution_postgres import (
    ACTION,
    T0,
    Registry,
    headline,
    register,
    registry,
    run,
)
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.db.models.user import User
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.instruments.models import Instrument, InstrumentRedirect, Venue
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.link_corrections import add_link, retract_link
from trading_platform.news.models import EventEntityLink, MarketEvent
from trading_platform.watchlists.models import Watchlist, WatchlistItem

MINUTE = timedelta(minutes=1)
FOMC = "Federal Reserve issues FOMC statement"


@pytest.fixture
def store(tmp_path):  # type: ignore[no-untyped-def]
    return RawArtifactStore(tmp_path / "raw")


@pytest.fixture
def signed_in(settings_factory, factory: Factory):  # type: ignore[no-untyped-def]
    """The client, and the id of the owner it is signed in as (a watchlist needs a real row)."""

    app, repo, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def real_session() -> AsyncIterator:  # type: ignore[type-arg]
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_session
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client, next(iter(repo.users.values())).id


@pytest.fixture
def api(signed_in):  # type: ignore[no-untyped-def]
    return signed_in[0]


def at(minutes: int):  # type: ignore[no-untyped-def]
    return T0 + minutes * MINUTE


def z(minutes: int) -> str:
    return at(minutes).isoformat().replace("+00:00", "Z")


class World:
    ids: Registry


async def world(factory: Factory, store: RawArtifactStore) -> Registry:
    """Three companies on two markets; an enforcement-action item for each, a rate decision with no
    company, and an item that is not an event at all."""

    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    await register(factory, issuer=ids.target_issuer, name="Target Corporation")
    await register(factory, issuer=ids.cat_issuer, name="Caterpillar Inc.")
    async with factory() as session:
        await session.execute(text("UPDATE venues SET country_code = 'US' WHERE mic = 'XNAS'"))
        await session.execute(
            text("UPDATE venues SET country_code = 'GB' WHERE mic = 'XNYS'")  # a test country
        )
        await session.commit()
    await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1, at=at(1))
    await headline(factory, store, f"{ACTION} against Target Corporation", 2, at=at(2))
    await headline(factory, store, f"{ACTION} against Caterpillar Inc.", 3, at=at(3))
    await headline(factory, store, FOMC, 4, at=at(4))
    async with factory() as session:
        await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(title="A notice that is not an event", source_item_id="plain"),
            Fetch("https://www.federalreserve.gov/feeds/press_monetary.xml", at(5), 200, b"<x/>"),
        )
        await session.commit()
    await run(factory, at(10))
    return ids


def titles(client: TestClient, **params: object) -> list[str]:
    response = client.get("/api/v1/news", params={"limit": 100, **params})  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    return sorted(item["title"] for item in response.json()["items"])


ACME = f"{ACTION} against Acme Robotics Inc."
TARGET = f"{ACTION} against Target Corporation"
CAT = f"{ACTION} against Caterpillar Inc."


async def test_no_filter_lists_everything_including_what_is_not_an_event(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    await world(factory, store)
    with api:
        assert titles(api) == sorted([ACME, TARGET, CAT, FOMC, "A notice that is not an event"])


async def test_an_instrument_finds_the_items_whose_event_is_about_it_or_its_issuer(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    ids = await world(factory, store)
    with api:
        assert titles(api, instrument_id=str(ids.acme_stock)) == [ACME]
        assert titles(api, instrument_id=str(ids.target_stock)) == [TARGET]
        assert titles(api, instrument_id=str(ids.cat_stock)) == [CAT]
        missing = api.get("/api/v1/news", params={"instrument_id": str(uuid.uuid4())})
        assert missing.status_code == 404
        assert api.get("/api/v1/news", params={"instrument_id": "nope"}).status_code == 422


async def test_an_item_that_is_not_an_event_is_in_none_of_these_views(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    ids = await world(factory, store)
    with api:
        for params in (
            {"instrument_id": str(ids.acme_stock)},
            {"event_type": "LEGAL_REGULATORY"},
            {"event_type": "CENTRAL_BANK_RATE_DECISION"},
            {"market": "XNAS"},
            {"country": "US"},
        ):
            assert "A notice that is not an event" not in titles(api, **params), params
        assert FOMC not in titles(api, market="XNAS")  # an event with no company has no market


async def test_an_event_type_narrows_to_that_kind_and_must_be_a_real_one(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    await world(factory, store)
    with api:
        assert titles(api, event_type="CENTRAL_BANK_RATE_DECISION") == [FOMC]
        assert titles(api, event_type="LEGAL_REGULATORY") == sorted([ACME, TARGET, CAT])
        assert titles(api, event_type="EARNINGS") == []
        assert api.get("/api/v1/news", params={"event_type": "MADE_UP"}).status_code == 422


async def test_a_market_and_a_country_find_the_items_of_companies_listed_there(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    await world(factory, store)
    with api:
        assert titles(api, market="XNAS") == [ACME]
        assert titles(api, market="xnys") == sorted([TARGET, CAT])  # not case sensitive
        assert titles(api, market="XLON") == []
        assert titles(api, country="us") == [ACME]
        assert titles(api, country="GB") == sorted([TARGET, CAT])
        assert titles(api, country="TR") == []
        for bad in ({"market": "NASDAQ"}, {"market": "XN"}, {"country": "USA"}, {"country": "1"}):
            assert api.get("/api/v1/news", params=bad).status_code == 422, bad


async def test_filters_combine_by_both_having_to_hold(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    ids = await world(factory, store)
    with api:
        assert titles(api, market="XNYS", instrument_id=str(ids.cat_stock)) == [CAT]
        assert titles(api, market="XNAS", instrument_id=str(ids.cat_stock)) == []
        assert titles(api, event_type="LEGAL_REGULATORY", country="GB") == sorted([TARGET, CAT])
        assert titles(api, event_type="CENTRAL_BANK_RATE_DECISION", country="GB") == []
        assert titles(api, q="Target", market="XNYS") == [TARGET]
        assert titles(api, official_only="true", country="US") == [ACME]


async def make_user(factory: Factory, user_id: uuid.UUID, email: str) -> uuid.UUID:
    async with factory() as session:
        session.add(
            User(
                id=user_id,
                email=email,
                password_hash="x",  # noqa: S106
                is_active=True,
                updated_at=T0,
            )
        )
        await session.commit()
    return user_id


async def watchlist(factory: Factory, owner: uuid.UUID, *instruments: uuid.UUID) -> uuid.UUID:
    watchlist_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            Watchlist(
                watchlist_id=watchlist_id,
                owner_user_id=owner,
                name=f"List {watchlist_id.hex[:6]}",
                normalized_name=f"list {watchlist_id.hex[:6]}",
                sort_order=1,
            )
        )
        await session.flush()
        for n, instrument in enumerate(instruments):
            session.add(
                WatchlistItem(
                    watchlist_item_id=uuid.uuid4(),
                    watchlist_id=watchlist_id,
                    instrument_id=instrument,
                    sort_order=n + 1,
                )
            )
        await session.commit()
    return watchlist_id


async def test_a_watchlist_finds_the_items_of_any_of_its_instruments(
    signed_in: tuple[TestClient, uuid.UUID],
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    ids = await world(factory, store)
    owner = await make_user(factory, signed_in[1], "owner@example.com")
    api = signed_in[0]
    both = await watchlist(factory, owner, ids.acme_stock, ids.target_stock)
    empty = await watchlist(factory, owner)
    with api:
        assert titles(api, watchlist_id=str(both)) == sorted([ACME, TARGET])
        assert titles(api, watchlist_id=str(empty)) == []
        # and it combines with the others
        assert titles(api, watchlist_id=str(both), market="XNYS") == [TARGET]
        assert titles(api, watchlist_id=str(both), instrument_id=str(ids.cat_stock)) == []


async def test_a_watchlist_is_the_owners_own_and_must_exist(
    signed_in: tuple[TestClient, uuid.UUID],
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    ids = await world(factory, store)
    api = signed_in[0]
    await make_user(factory, signed_in[1], "owner@example.com")
    someone_else = await make_user(factory, uuid.uuid4(), "other@example.com")
    theirs = await watchlist(factory, someone_else, ids.acme_stock)
    with api:
        assert api.get("/api/v1/news", params={"watchlist_id": str(theirs)}).status_code == 404
        assert (
            api.get("/api/v1/news", params={"watchlist_id": str(uuid.uuid4())}).status_code == 404
        )
        assert api.get("/api/v1/news", params={"watchlist_id": "nope"}).status_code == 422


async def test_a_merged_instrument_and_a_direct_link_are_found_by_every_name_of_it(
    signed_in: tuple[TestClient, uuid.UUID],
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    """The rate decision has no company. A person ties it to an old listing of Acme that was merged
    into the current one: it is then Acme's by its new id, its old id, a watchlist holding the new
    one and the market the old listing traded on, through a link to the instrument itself."""

    ids = await world(factory, store)
    old = uuid.uuid4()
    async with factory() as session:
        nasdaq = (
            await session.execute(select(Venue.venue_id).where(Venue.mic == "XNAS"))
        ).scalar_one()
        session.add(
            Instrument(
                instrument_id=old,
                instrument_type="EQUITY_COMMON",
                display_symbol="OLDACME",
                display_name="Acme (old listing)",
                primary_venue_id=nasdaq,
                lifecycle_status="DELISTED",
                classification_source="t",
                classification_confidence=1,
            )
        )
        await session.flush()
        session.add(
            InstrumentRedirect(
                old_instrument_id=old, new_instrument_id=ids.acme_stock, reason="merged"
            )
        )
        decision = (
            await session.execute(
                select(MarketEvent.event_id).where(
                    MarketEvent.event_type == "CENTRAL_BANK_RATE_DECISION"
                )
            )
        ).scalar_one()
        await add_link(session, decision, instrument_id=old, note="Checked by hand.", now=at(20))
        await session.commit()
    api = signed_in[0]
    owner = await make_user(factory, signed_in[1], "owner@example.com")
    watching = await watchlist(factory, owner, ids.acme_stock)
    with api:
        for params in (
            {"instrument_id": str(ids.acme_stock)},
            {"instrument_id": str(old)},  # an old id means what it was merged into
            {"watchlist_id": str(watching)},
        ):
            assert titles(api, as_of=z(30), **params) == sorted([ACME, FOMC]), params
            assert titles(api, as_of=z(15), **params) == [ACME], params  # tied at minute 20
        assert titles(api, as_of=z(30), market="XNAS") == sorted([ACME, FOMC])
        assert titles(api, as_of=z(15), market="XNAS") == [ACME]


async def test_every_filter_is_a_point_in_time_view(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    ids = await world(factory, store)  # the company links were made at minute 10
    async with factory() as session:
        link = (
            (
                await session.execute(
                    select(EventEntityLink).where(
                        EventEntityLink.issuer_id == ids.acme_issuer,
                        EventEntityLink.retracted_at.is_(None),
                    )
                )
            )
            .scalars()
            .first()
        )
        assert link is not None
        await retract_link(session, link.link_id, note="Wrong company.", now=at(30))
        await session.commit()
    with api:
        # before the link existed the item was not tied to the company
        for params in (
            {"instrument_id": str(ids.acme_stock)},
            {"market": "XNAS"},
            {"country": "US"},
        ):
            assert titles(api, as_of=z(9), **params) == [], params
            assert titles(api, as_of=z(20), **params) == [ACME], params
            assert titles(api, as_of=z(40), **params) == [], params  # retracted at minute 30
            assert titles(api, **params) == [], params
        # the type is as old as the event
        assert titles(api, as_of=z(5), event_type="CENTRAL_BANK_RATE_DECISION") == [FOMC]
        assert titles(api, as_of=z(3), event_type="CENTRAL_BANK_RATE_DECISION") == []


async def test_an_item_shows_what_its_event_is_tied_to_as_known_then(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    ids = await world(factory, store)
    with api:
        now = api.get("/api/v1/news", params={"limit": 100}).json()["items"]
        by_title = {item["title"]: item for item in now}
        acme = by_title[ACME]
        assert acme["event_type"] == "LEGAL_REGULATORY"
        names = sorted(e["name"] for e in acme["entities"])
        assert any("Acme Robotics" in n for n in names)
        assert all(e["entity_type"] in ("ISSUER", "INSTRUMENT") for e in acme["entities"])
        assert {e["instrument_id"] for e in acme["entities"] if e["instrument_id"]} <= {
            str(ids.acme_stock)
        }
        assert by_title[FOMC]["entities"] == []
        assert by_title["A notice that is not an event"]["entities"] == []
        # earlier, before the company was recognised, the event is there and the tie is not
        earlier = api.get("/api/v1/news", params={"limit": 100, "as_of": z(9)}).json()["items"]
        assert [i["entities"] for i in earlier if i["title"] == ACME] == [[]]
        # the detail of an item carries the same
        detail = api.get(f"/api/v1/news/{acme['news_id']}").json()["item"]
        assert detail["entities"] == acme["entities"]
        past = api.get(f"/api/v1/news/{acme['news_id']}", params={"as_of": z(9)}).json()["item"]
        assert past["entities"] == []


async def test_a_filtered_feed_pages_by_cursor_without_repeating_or_skipping(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,
) -> None:
    await world(factory, store)
    seen: list[str] = []
    cursor = None
    with api:
        while True:
            params = {"limit": 1, "event_type": "LEGAL_REGULATORY"}
            if cursor:
                params["cursor"] = cursor
            body = api.get("/api/v1/news", params=params).json()
            seen += [item["title"] for item in body["items"]]
            cursor = body["next_cursor"]
            if cursor is None:
                break
    assert sorted(seen) == sorted([ACME, TARGET, CAT]) and len(seen) == 3
