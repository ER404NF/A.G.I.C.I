"""Typed publisher items become events on real PostgreSQL (M9.20, M9.42 steps 23-24).

The rules under test: an item becomes an event only when its feed or a narrow headline rule says
what it is, and from the moment it was first seen; the type comes from the FIRST headline, never a
later edit; nothing is filed under OTHER; the SEC filings' own events are left alone; a run again
changes nothing; and a past view of the events cannot see an event before its item was seen.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform import cli as root_cli
from trading_platform.api.dependencies import get_db
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news.event_typing import event_id_for_item, type_items
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.models import MarketEvent, MarketEventNews, NewsItem
from trading_platform.news.registry import NewsConfig, sync_sources

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
MONETARY = "https://www.federalreserve.gov/feeds/press_monetary.xml"
ALL = "https://www.federalreserve.gov/feeds/press_all.xml"
SPEECHES = "https://www.federalreserve.gov/feeds/speeches.xml"
ECB = "https://www.ecb.europa.eu/rss/press.html"

CONFIG = NewsConfig.model_validate(
    {
        "version": 1,
        "user_agent": "agici-research/0.1 (test)",
        "sources": [
            {
                "source_id": "fed_press",
                "display_name": "Federal Reserve press releases",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": MONETARY}, {"url": ALL}],
            },
            {
                "source_id": "fed_speeches",
                "display_name": "Federal Reserve speeches",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": SPEECHES, "default_event_type": "CENTRAL_BANK_SPEECH"}],
            },
            {
                "source_id": "ecb_press",
                "display_name": "ECB press",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": ECB}],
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
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


async def put(  # type: ignore[no-untyped-def]
    factory,
    store,
    source,
    title,
    *,
    feed,
    item_id,
    at=T0,
    published="Mon, 19 Oct 2026 11:55:00 GMT",
):
    async with factory() as session:
        result = await observe_item(
            session,
            store,
            source,
            IncomingItem(title=title, source_item_id=item_id, published_at=published),
            Fetch(feed, at, 200, b"<x/>"),
        )
        await session.commit()
    return result.news_id


async def setup(factory: Factory) -> None:
    async with factory() as session:
        await sync_sources(session, CONFIG)
        await session.commit()


async def run(factory: Factory):  # type: ignore[no-untyped-def]
    async with factory() as session:
        result = await type_items(session, CONFIG)
        await session.commit()
    return result


async def events(factory: Factory) -> list[MarketEvent]:
    async with factory() as session:
        return list(
            (await session.execute(select(MarketEvent).order_by(MarketEvent.event_time))).scalars()
        )


async def test_an_item_a_rule_recognises_becomes_an_event_available_from_when_it_was_seen(
    factory: Factory, store: RawArtifactStore
) -> None:
    await setup(factory)
    news_id = await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="a",
        at=T0 + timedelta(minutes=3),
    )
    result = await run(factory)
    assert (result.looked_at, result.events_created, result.untyped) == (1, 1, 0)
    (event,) = await events(factory)
    assert event.event_id == event_id_for_item(news_id)
    assert (event.event_type, event.confidence) == ("CENTRAL_BANK_RATE_DECISION", "INFERRED")
    assert (event.classification_rule, event.taxonomy_version) == ("fed.fomc_statement", "1")
    assert event.event_time == datetime(2026, 10, 19, 11, 55, tzinfo=UTC)  # the publisher's time
    assert event.first_public_observed_at == T0 + timedelta(minutes=3)  # when we first saw it
    assert event.primary_source_news_id == news_id
    async with factory() as session:
        joined = (
            (
                await session.execute(
                    select(MarketEventNews.news_id).where(
                        MarketEventNews.event_id == event.event_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert joined == [news_id]


async def test_a_feed_that_says_what_it_carries_types_its_items_from_the_source_itself(
    factory: Factory, store: RawArtifactStore
) -> None:
    await setup(factory)
    await put(
        factory,
        store,
        "fed_speeches",
        "Bowman, Supervision and Regulation",
        feed=SPEECHES,
        item_id="s",
    )
    # the same source's item first seen through a feed the registry says nothing about: untyped
    await put(
        factory,
        store,
        "fed_speeches",
        "Waller, Payments in the Age of AI Agents",
        feed=ALL,
        item_id="w",
    )
    result = await run(factory)
    assert (result.events_created, result.untyped) == (1, 1)
    (event,) = await events(factory)
    assert (event.event_type, event.confidence) == ("CENTRAL_BANK_SPEECH", "STRUCTURED_PRIMARY")
    assert event.classification_rule == "feed_default:CENTRAL_BANK_SPEECH"


async def test_nothing_is_filed_under_other_and_a_run_again_changes_nothing(
    factory: Factory, store: RawArtifactStore
) -> None:
    await setup(factory)
    await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve Board announces approval of application by X Bank",
        feed=ALL,
        item_id="a",
    )
    await put(
        factory, store, "ecb_press", "Christine Lagarde: IMFC Statement", feed=ECB, item_id="b"
    )
    await put(
        factory,
        store,
        "fed_press",
        "Minutes of the Federal Open Market Committee, September 15-16, 2026",
        feed=MONETARY,
        item_id="c",
    )
    first = await run(factory)
    assert (first.looked_at, first.events_created, first.untyped) == (3, 1, 2)
    again = await run(factory)
    # the typed item has its event and is not looked at again; the two untyped ones are, and stay so
    assert (again.looked_at, again.events_created, again.untyped) == (2, 0, 2)
    assert [e.event_type for e in await events(factory)] == ["CENTRAL_BANK_MINUTES"]


async def test_the_type_comes_from_the_first_headline_never_from_a_later_edit(
    factory: Factory, store: RawArtifactStore
) -> None:
    await setup(factory)
    # typed at first sight, then the publisher rewrites the headline into something no rule knows
    typed = await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="t",
    )
    # untyped at first sight, then rewritten into exactly a headline a rule matches
    untyped = await put(factory, store, "fed_press", "Press release", feed=MONETARY, item_id="u")
    await run(factory)
    await put(
        factory,
        store,
        "fed_press",
        "Statement (corrected)",
        feed=MONETARY,
        item_id="t",
        at=T0 + timedelta(minutes=30),
    )
    await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="u",
        at=T0 + timedelta(minutes=30),
    )
    again = await run(factory)
    assert again.events_created == 0  # the rewritten one is not retyped from its later headline
    found = await events(factory)
    assert [e.primary_source_news_id for e in found] == [typed]
    assert untyped not in {e.primary_source_news_id for e in found}


async def test_an_item_with_no_stated_zone_has_an_event_with_no_time(
    factory: Factory, store: RawArtifactStore
) -> None:
    await setup(factory)
    await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="z",
        published="2026-10-19 11:55:00",
    )
    await run(factory)
    (event,) = await events(factory)
    assert event.event_time is None  # no exact time is claimed, so none is invented


async def test_the_sec_filings_own_events_are_left_alone(
    factory: Factory, store: RawArtifactStore
) -> None:
    from tests.integration.test_fundamentals_normalize_postgres import load_world
    from tests.integration.test_news_filing_events_postgres import bridge

    await setup(factory)
    await load_world(factory, store)
    await bridge(factory, store)
    before = await _count(factory)
    result = await run(factory)
    assert result.looked_at == 0 and await _count(factory) == before == 3


async def test_an_item_of_a_built_in_source_is_not_this_modules_to_type(
    factory: Factory, store: RawArtifactStore
) -> None:
    from trading_platform.news.derived import SEC_FILINGS, ensure_derived_source

    await setup(factory)
    async with factory() as session:
        await ensure_derived_source(session, SEC_FILINGS)
        await observe_item(
            session,
            store,
            "sec_filings",
            IncomingItem(title="Initech filed 8-K", source_item_id="0000000000-26-000001"),
            Fetch("https://www.sec.gov/x", T0, 200, b"<x/>"),
        )
        await session.commit()
    result = await run(factory)
    assert (result.looked_at, result.events_created, result.untyped) == (0, 0, 0)


async def _count(factory: Factory) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(MarketEvent))).scalar_one()


async def test_a_past_view_cannot_see_an_event_before_its_item_was_first_seen(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await setup(factory)
    seen = T0 + timedelta(minutes=10)
    await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="p",
        at=seen,
    )
    await run(factory)  # typed long after: that must not make the event late

    def z(moment: datetime) -> str:
        return moment.isoformat().replace("+00:00", "Z")

    with api:
        before = api.get(f"/api/v1/events?as_of={z(seen - timedelta(seconds=1))}").json()["events"]
        after = api.get(f"/api/v1/events?as_of={z(seen)}").json()["events"]
        by_type = api.get("/api/v1/events?event_type=CENTRAL_BANK_RATE_DECISION").json()["events"]
    assert before == []
    assert [e["event_type"] for e in after] == ["CENTRAL_BANK_RATE_DECISION"]
    assert after[0]["headline"] == "Federal Reserve issues FOMC statement"
    assert after[0]["source_name"] == "Federal Reserve press releases"
    assert after[0]["entities"] == []  # a rate decision names no company, and none is guessed
    assert len(by_type) == 1


async def test_the_news_feed_shows_an_items_event_type_only_from_when_the_event_was_known(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    import uuid

    await setup(factory)
    typed = await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="a",
    )
    plain = await put(
        factory,
        store,
        "fed_press",
        "Agencies publish resolution plan feedback",
        feed=ALL,
        item_id="b",
        at=T0 + timedelta(minutes=1),
    )
    await run(factory)
    # an event made known an hour after its item (a person decided later) is not in an earlier view
    async with factory() as session:
        late_event = uuid.uuid4()
        session.add(
            MarketEvent(
                event_id=late_event,
                event_type="LEGAL_REGULATORY",
                first_public_observed_at=T0 + timedelta(hours=1),
                confidence="REPORTED",
                primary_source_news_id=plain,
            )
        )
        await session.flush()
        session.add(MarketEventNews(event_id=late_event, news_id=plain))
        await session.commit()

    def z(moment: datetime) -> str:
        return moment.isoformat().replace("+00:00", "Z")

    with api:
        now = {i["news_id"]: i for i in api.get("/api/v1/news").json()["items"]}
        early = {
            i["news_id"]: i
            for i in api.get(f"/api/v1/news?as_of={z(T0 + timedelta(minutes=30))}").json()["items"]
        }
        detail_now = api.get(f"/api/v1/news/{plain}").json()["item"]
        detail_early = api.get(
            f"/api/v1/news/{plain}?as_of={z(T0 + timedelta(minutes=30))}"
        ).json()["item"]
    assert now[str(typed)]["event_type"] == "CENTRAL_BANK_RATE_DECISION"
    assert (
        now[str(plain)]["event_type"] == "LEGAL_REGULATORY"
        and detail_now["event_type"] == "LEGAL_REGULATORY"
    )
    assert early[str(typed)]["event_type"] == "CENTRAL_BANK_RATE_DECISION"
    assert early[str(plain)]["event_type"] is None and detail_early["event_type"] is None


async def test_one_item_cannot_be_the_primary_source_of_two_events(
    factory: Factory, store: RawArtifactStore
) -> None:
    import uuid

    from sqlalchemy.exc import IntegrityError

    await setup(factory)
    news_id = await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="a",
    )
    await run(factory)
    async with factory() as session:
        session.add(
            MarketEvent(
                event_id=uuid.uuid4(),
                event_type="OTHER",
                first_public_observed_at=T0,
                confidence="REPORTED",
                primary_source_news_id=news_id,
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()


async def test_the_events_api_says_how_each_type_was_decided(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await setup(factory)
    await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="a",
    )
    await put(
        factory,
        store,
        "fed_speeches",
        "Bowman, Supervision and Regulation",
        feed=SPEECHES,
        item_id="b",
    )
    await run(factory)
    with api:
        body = api.get("/api/v1/events").json()["events"]
    by_type = {e["event_type"]: e for e in body}
    assert by_type["CENTRAL_BANK_RATE_DECISION"]["classification_rule"] == "fed.fomc_statement"
    assert by_type["CENTRAL_BANK_RATE_DECISION"]["taxonomy_version"] == "1"
    assert (
        by_type["CENTRAL_BANK_SPEECH"]["classification_rule"] == "feed_default:CENTRAL_BANK_SPEECH"
    )
    assert by_type["CENTRAL_BANK_SPEECH"]["confidence"] == "STRUCTURED_PRIMARY"


async def test_the_command_types_items_and_refuses_a_bad_config(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await setup(factory)
    await put(
        factory,
        store,
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed=MONETARY,
        item_id="c",
    )
    await put(
        factory,
        store,
        "fed_press",
        "Agencies publish resolution plan feedback",
        feed=ALL,
        item_id="d",
    )
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(),
    )
    config_path = tmp_path / "news_sources.yaml"
    config_path.write_text(yaml.safe_dump(CONFIG.model_dump(mode="json")), encoding="utf-8")

    async def run_cli(path: Path, *argv: str) -> tuple[int, str]:
        args = root_cli.build_parser().parse_args(["news", "--config", str(path), *argv])
        code = await asyncio.to_thread(args.func, args)
        return code, capsys.readouterr().out

    code, out = await run_cli(config_path, "classify")
    assert code == 0 and "2 item(s) without an event looked at: 1 typed" in out
    assert "1 left untyped" in out
    code, out = await run_cli(config_path, "--json", "classify")
    assert code == 0 and json.loads(out) == {"looked_at": 1, "events_created": 0, "untyped": 1}
    code, out = await run_cli(tmp_path / "missing.yaml", "classify")
    assert code == 2 and out.startswith("error:")
    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(NewsItem))).scalar_one() == 2


def test_a_default_type_must_be_in_the_taxonomy() -> None:
    bad = {
        "version": 1,
        "user_agent": "agici-research/0.1 (test)",
        "sources": [
            {
                "source_id": "x_source",
                "display_name": "X",
                "authority_class": "OTHER",
                "feeds": [
                    {"url": "https://x.example/feed.xml", "default_event_type": "WORLD_ENDS"}
                ],
            }
        ],
    }
    with pytest.raises(ValueError, match="taxonomy type"):
        NewsConfig.model_validate(bad)
