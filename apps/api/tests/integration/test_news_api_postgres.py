"""The news API on real PostgreSQL (M9.36): the feed, cursor paging, point-in-time reads, detail and
source health. Items go in through the real ``observe_item``, so what the API serves is what the
pipeline wrote."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.api.routes.news import get_news_config
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.corrections import record_status
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.models import NewsSource
from trading_platform.news.registry import NewsConfig

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)

CONFIG = NewsConfig.model_validate(
    {
        "version": 1,
        "user_agent": "agici-research/0.1 (test)",
        "sources": [
            {
                "source_id": "fed",
                "display_name": "Federal Reserve",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": "https://fed.example.gov/press.xml"}],
            },
            {
                "source_id": "paper",
                "display_name": "A newspaper",
                "authority_class": "NEWS_PUBLISHER",
                "feeds": [{"url": "https://news.example.com/feed.xml"}],
            },
        ],
    }
)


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
    app.dependency_overrides[get_news_config] = lambda: CONFIG
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


async def add_sources(factory: Factory) -> None:
    async with factory() as session:
        session.add(
            NewsSource(
                source_id="fed",
                display_name="Federal Reserve",
                authority_class="PRIMARY_CENTRAL_BANK",
            )
        )
        session.add(
            NewsSource(
                source_id="paper", display_name="A newspaper", authority_class="NEWS_PUBLISHER"
            )
        )
        await session.commit()


async def put(  # type: ignore[no-untyped-def]
    factory,
    store,
    source,
    title,
    *,
    at=T0,
    published=None,
    item_id=None,
    url=None,
    lang="en",
    summary=None,
):
    async with factory() as session:
        result = await observe_item(
            session,
            store,
            source,
            IncomingItem(
                title=title,
                source_item_id=item_id or title,
                url=url,
                language=lang,
                published_at=published,
                summary=summary,
            ),
            Fetch("https://x.example/feed", at, 200, b"<x/>"),
        )
        await session.commit()
    return result.news_id


def pub(minutes_ago: int) -> str:
    return (T0 - timedelta(minutes=minutes_ago)).strftime("%a, %d %b %Y %H:%M:%S GMT")


async def test_the_feed_is_newest_first_and_marks_official_sources(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    await put(factory, store, "fed", "FOMC statement", at=T0, published=pub(5))
    await put(
        factory, store, "paper", "Markets react", at=T0 + timedelta(minutes=1), published=pub(1)
    )
    with api:
        body = api.get("/api/v1/news").json()
    titles = [i["title"] for i in body["items"]]
    assert titles == ["Markets react", "FOMC statement"] and body["next_cursor"] is None
    fed = body["items"][1]
    assert (fed["source_name"], fed["authority_class"], fed["is_official"]) == (
        "Federal Reserve",
        "PRIMARY_CENTRAL_BANK",
        True,
    )
    assert body["items"][0]["is_official"] is False
    # the publisher's claim and our first sight are two fields
    assert fed["published_at"].startswith("2026-10-19T11:55:00")
    assert fed["published_at_confidence"] == "EXPLICIT_OFFSET"
    assert fed["first_observed_at"].startswith("2026-10-19T12:00:00")
    assert fed["availability"] == "LIVE" and fed["status"] == "ACTIVE"


async def test_items_seen_together_come_in_publication_order(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    for minutes_ago in (50, 10, 30, 20, 40):  # one poll: all share first_observed_at
        await put(factory, store, "fed", f"story {minutes_ago}", at=T0, published=pub(minutes_ago))
    with api:
        titles = [i["title"] for i in api.get("/api/v1/news").json()["items"]]
    assert titles == [f"story {m}" for m in (10, 20, 30, 40, 50)]  # newest publication first


async def test_cursor_paging_neither_repeats_nor_skips_even_when_the_feed_grows(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    for n in range(7):  # seven items in one poll, so every page boundary falls among ties
        await put(factory, store, "fed", f"batch {n}", at=T0, published=pub(60 - n))
    with api:
        first = api.get("/api/v1/news?limit=3").json()
        assert len(first["items"]) == 3 and first["next_cursor"]
        # the feed gains items while we are reading it
        await put(factory, store, "fed", "arrived later", at=T0 + timedelta(minutes=5))
        second = api.get(f"/api/v1/news?limit=3&cursor={first['next_cursor']}").json()
        third = api.get(f"/api/v1/news?limit=3&cursor={second['next_cursor']}").json()
    seen = [i["title"] for page in (first, second, third) for i in page["items"]]
    assert seen == [f"batch {n}" for n in range(7)][::-1]  # publication order, across pages
    assert len(seen) == len(set(seen)) == 7  # no repeat, no skip
    assert "arrived later" not in seen  # newer than the cursor: it is on the first page next time
    assert third["next_cursor"] is None


async def test_filters_narrow_the_feed(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    await put(factory, store, "fed", "FOMC statement on rates", at=T0, lang="en")
    await put(factory, store, "paper", "Faiz kararı açıklandı", at=T0, lang="tr")
    await put(factory, store, "paper", "100% sure: rates_up", at=T0 + timedelta(minutes=1))
    # near-misses that a wildcard or a lost backslash would wrongly match
    await put(factory, store, "paper", "rates up (spaced)", at=T0 + timedelta(minutes=2))
    await put(factory, store, "paper", "the path a\\b", at=T0 + timedelta(minutes=3))
    await put(factory, store, "paper", "the path ab", at=T0 + timedelta(minutes=4))
    with api:

        def titles(query: str) -> list[str]:
            return sorted(i["title"] for i in api.get(f"/api/v1/news?{query}").json()["items"])

        assert titles("official_only=true") == ["FOMC statement on rates"]
        assert titles("source_id=paper") == [
            "100% sure: rates_up",
            "Faiz kararı açıklandı",
            "rates up (spaced)",
            "the path a\\b",
            "the path ab",
        ]
        assert titles("language=tr") == ["Faiz kararı açıklandı"]
        assert titles("q=fomc") == ["FOMC statement on rates"]  # case-insensitive substring
        # % and _ in the search text mean themselves, not wildcards
        assert titles("q=100%25") == ["100% sure: rates_up"]
        assert titles("q=rates_up") == ["100% sure: rates_up"]  # not "rates up (spaced)"
        assert titles("q=path%20a%5Cb") == ["the path a\\b"]  # not "the path ab"
        assert titles("q=rates%25up") == []
        assert titles("q=%25") == ["100% sure: rates_up"]
        assert titles("q=zzz") == []


async def test_a_point_in_time_read_cannot_see_an_item_first_observed_later(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    await put(factory, store, "fed", "Early item", at=T0, published=pub(120))
    await put(factory, store, "fed", "Late item", at=T0 + timedelta(hours=2), published=pub(300))
    cutoff = (T0 + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    with api:
        past = api.get(f"/api/v1/news?as_of={cutoff}").json()
        now = api.get("/api/v1/news").json()
    assert [i["title"] for i in past["items"]] == ["Early item"]
    assert past["as_of"].startswith("2026-10-19T13:00")
    # the late item was PUBLISHED before the early one, but we saw it later: it is not knowable then
    assert {i["title"] for i in now["items"]} == {"Early item", "Late item"}


async def test_a_point_in_time_read_serves_the_version_known_then_not_the_latest(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    await put(factory, store, "fed", "Fed holds rates", at=T0, item_id="A-1", published=pub(5))
    await put(
        factory, store, "fed", "Fed holds rates, 9-2", at=T0 + timedelta(minutes=30), item_id="A-1"
    )

    def at(minutes: int) -> str:
        return (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")

    with api:
        before = api.get(f"/api/v1/news?as_of={at(10)}").json()["items"]
        after = api.get(f"/api/v1/news?as_of={at(40)}").json()["items"]
        # the headline, the status and the revision number are the ones knowable at that moment
        assert [(i["title"], i["status"], i["current_revision"]) for i in before] == [
            ("Fed holds rates", "ACTIVE", 1)
        ]
        assert [(i["title"], i["status"], i["current_revision"]) for i in after] == [
            ("Fed holds rates, 9-2", "UPDATED", 2)
        ]
        # "last seen" in a past view is not later than that view
        assert before[0]["last_observed_at"].startswith("2026-10-19T12:00:00")
        # search and the changed-after-publishing filter judge the version known then
        assert api.get(f"/api/v1/news?as_of={at(10)}&q=9-2").json()["items"] == []
        assert len(api.get(f"/api/v1/news?as_of={at(40)}&q=9-2").json()["items"]) == 1
        assert len(api.get(f"/api/v1/news?as_of={at(10)}&q=holds").json()["items"]) == 1
        assert api.get(f"/api/v1/news?as_of={at(10)}&corrections_only=true").json()["items"] == []
        assert (
            len(api.get(f"/api/v1/news?as_of={at(40)}&corrections_only=true").json()["items"]) == 1
        )
        # the present is unchanged
        now = api.get("/api/v1/news").json()["items"]
        assert [(i["title"], i["status"]) for i in now] == [("Fed holds rates, 9-2", "UPDATED")]


async def test_a_point_in_time_detail_hides_later_versions_and_later_facts(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    news_id = await put(factory, store, "fed", "Fed holds rates", at=T0, item_id="A-1")
    await put(
        factory, store, "fed", "Fed holds rates, 9-2", at=T0 + timedelta(minutes=30), item_id="A-1"
    )
    # an older sighting turns up late: the item carries a note about that, learned only now
    await put(factory, store, "fed", "Fed holds rates", at=T0 - timedelta(minutes=5), item_id="A-1")
    late = await put(factory, store, "fed", "Seen at two", at=T0 + timedelta(hours=2))

    def at(minutes: int) -> str:
        return (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")

    with api:
        now = api.get(f"/api/v1/news/{news_id}").json()
        past = api.get(f"/api/v1/news/{news_id}?as_of={at(10)}").json()
        gone = api.get(f"/api/v1/news/{late}?as_of={at(10)}")
        no_zone = api.get(f"/api/v1/news/{news_id}?as_of=2026-10-19T12:10:00")
        listed = api.get(f"/api/v1/news?as_of={at(10)}").json()["items"]
    assert [r["revision_number"] for r in now["revisions"]] == [1, 2]
    assert [r["revision_number"] for r in past["revisions"]] == [1]
    assert past["item"]["title"] == "Fed holds rates" and past["item"]["status"] == "ACTIVE"
    assert past["as_of"].startswith("2026-10-19T12:10")
    assert [(r["status"], r["basis"], r["note"]) for r in now["revisions"]] == [
        ("ACTIVE", "PUBLISHER_FEED", None),
        ("UPDATED", "PUBLISHER_FEED", None),
    ]
    # an item first seen after that moment is not there at all, and a bare time is refused
    assert gone.status_code == 404 and no_zone.status_code == 422
    # a note learned later (an out-of-order sighting) is not part of a past view
    assert "OBSERVED_OUT_OF_ORDER" in now["item"]["flags"]
    assert "OBSERVED_OUT_OF_ORDER" not in past["item"]["flags"]
    assert "OBSERVED_OUT_OF_ORDER" not in listed[0]["flags"]


async def test_a_retraction_is_visible_from_the_moment_it_was_recorded_and_not_before(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    news_id = await put(factory, store, "fed", "Fed raises rates", at=T0, item_id="A-1")
    async with factory() as session:
        await record_status(
            session,
            news_id,
            "RETRACTED",
            note="Issued in error; the bank withdrew it.",
            observed_at=T0 + timedelta(minutes=30),
        )
        await session.commit()

    def at(minutes: int) -> str:
        return (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")

    with api:
        before = api.get(f"/api/v1/news?as_of={at(10)}").json()["items"]
        after = api.get(f"/api/v1/news?as_of={at(40)}").json()["items"]
        flagged = api.get("/api/v1/news?corrections_only=true").json()["items"]
        flagged_then = api.get(f"/api/v1/news?corrections_only=true&as_of={at(10)}").json()["items"]
        detail = api.get(f"/api/v1/news/{news_id}").json()
        detail_then = api.get(f"/api/v1/news/{news_id}?as_of={at(10)}").json()
    assert [i["status"] for i in before] == ["ACTIVE"]  # the original claim stood until then
    assert [i["status"] for i in after] == ["RETRACTED"]
    assert [i["status"] for i in flagged] == ["RETRACTED"] and flagged_then == []
    # the retracted item is still there, with its original text and both moments
    assert flagged[0]["title"] == "Fed raises rates"
    assert [(r["revision_number"], r["status"], r["basis"]) for r in detail["revisions"]] == [
        (1, "ACTIVE", "PUBLISHER_FEED"),
        (2, "RETRACTED", "OPERATOR"),
    ]
    assert detail["revisions"][1]["note"] == "Issued in error; the bank withdrew it."
    assert detail["revisions"][1]["observed_at"].startswith("2026-10-19T12:30")
    # a past view of the detail neither shows the retraction nor its note
    assert [r["status"] for r in detail_then["revisions"]] == ["ACTIVE"]
    assert detail_then["item"]["status"] == "ACTIVE"


async def test_observation_time_filters_are_inclusive(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    for hours in (0, 1, 2):
        await put(factory, store, "fed", f"item {hours}", at=T0 + timedelta(hours=hours))
    lo = (T0 + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    hi = (T0 + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    with api:
        both = api.get(f"/api/v1/news?observed_from={lo}&observed_to={hi}").json()
        from_only = api.get(f"/api/v1/news?observed_from={lo}").json()
    assert [i["title"] for i in both["items"]] == ["item 1"]
    assert {i["title"] for i in from_only["items"]} == {"item 1", "item 2"}


async def test_detail_shows_the_item_with_every_revision_and_the_sources_policy(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await add_sources(factory)
    news_id = await put(
        factory, store, "fed", "Fed holds rates", at=T0, item_id="A-1", published=pub(5)
    )
    await put(
        factory, store, "fed", "Fed holds rates, 9-2", at=T0 + timedelta(minutes=30), item_id="A-1"
    )
    with api:
        body = api.get(f"/api/v1/news/{news_id}").json()
    assert body["item"]["title"] == "Fed holds rates, 9-2" and body["item"]["status"] == "UPDATED"
    assert [(r["revision_number"], r["title"]) for r in body["revisions"]] == [
        (1, "Fed holds rates"),
        (2, "Fed holds rates, 9-2"),
    ]
    assert body["revisions"][0]["observed_at"].startswith("2026-10-19T12:00:00")
    assert body["copyright_policy"] == "METADATA_ONLY"
    assert "original claim" in body["note"]


async def test_source_health_is_read_from_what_the_collector_recorded(
    api: TestClient, factory: Factory
) -> None:
    await add_sources(factory)
    with api:
        body = api.get("/api/v1/news/sources").json()
    by_id = {s["source_id"]: s for s in body["sources"]}
    assert by_id["fed"]["is_official"] is True and by_id["paper"]["is_official"] is False
    feed = by_id["fed"]["feeds"][0]
    assert feed["url"] == "https://fed.example.gov/press.xml"
    assert feed["health"] == "STALE" and "never" in feed["reason"]  # never polled yet
    assert feed["items_last_24h"] == 0 and feed["consecutive_failures"] == 0


async def test_the_routes_refuse_bad_input_and_need_the_owner(
    api: TestClient, factory: Factory
) -> None:
    await add_sources(factory)
    with api:
        assert api.get(f"/api/v1/news/{uuid.uuid4()}").status_code == 404
        assert api.get("/api/v1/news/not-a-uuid").status_code == 422
        assert api.get("/api/v1/news?cursor=garbage").status_code == 422
        assert api.get("/api/v1/news?cursor=e30").status_code == 422  # valid base64, wrong content
        assert api.get("/api/v1/news?as_of=2026-10-19T12:00:00").status_code == 422  # no zone
        assert api.get("/api/v1/news?observed_from=2026-10-19T12:00:00").status_code == 422
        reversed_range = (
            "/api/v1/news?observed_from=2026-10-20T00:00:00Z&observed_to=2026-10-19T00:00:00Z"
        )
        assert api.get(reversed_range).status_code == 422
        assert api.get("/api/v1/news?limit=0").status_code == 422
        assert api.get("/api/v1/news?limit=101").status_code == 422
        api.cookies.clear()
        for path in ("/api/v1/news", f"/api/v1/news/{uuid.uuid4()}", "/api/v1/news/sources"):
            assert api.get(path).status_code == 401, path
