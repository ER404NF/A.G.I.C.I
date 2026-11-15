"""Near-duplicate items from stored news, on real PostgreSQL (M9.16, M9.17, M9.42 step 31).

The rules under test: the comparison reads each item's headline as it was first seen (a later edit
changes nothing), only publishers' items inside the window and never the SEC filing bridge's, the
companies and type of the event an item started and the site it lives on; a story told by several
publishers groups, the same words about different companies do not, and the command only reports.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.integration.test_news_entity_resolution_postgres import (
    ACTION,
    T0,
    headline,
    register,
    registry,
    run,
)
from trading_platform import cli as root_cli
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news import duplicates
from trading_platform.news.derived import SEC_FILINGS, ensure_derived_source
from trading_platform.news.duplicates import Verdict, cluster, load_docs, score_pair
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.link_corrections import retract_link
from trading_platform.news.models import EventEntityLink, MarketEvent, NewsItem, NewsRevision
from trading_platform.news.registry import NewsConfig, sync_sources

STORY = "Acme Corp raises full-year profit forecast on strong demand"
OTHER = "Globex Inc names new chief financial officer after resignation"
SOURCES = ("wire_a", "outlet_b", "outlet_c")
CONFIG = NewsConfig.model_validate(
    {
        "version": 1,
        "user_agent": "agici-research/0.1 (test)",
        "sources": [
            {
                "source_id": source,
                "display_name": source,
                "authority_class": "NEWS_PUBLISHER",
                "feeds": [{"url": f"https://{source}.example.com/feed.xml"}],
            }
            for source in SOURCES
        ]
        + [
            {
                "source_id": "fed_press",
                "display_name": "Federal Reserve press releases",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": "https://www.federalreserve.gov/feeds/press_monetary.xml"}],
            }
        ],
    }
)


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def sources(factory: Factory) -> None:
    async with factory() as session:
        await sync_sources(session, CONFIG)
        await ensure_derived_source(session, SEC_FILINGS)
        await session.commit()


async def observe(
    factory: Factory,
    store: RawArtifactStore,
    source: str,
    title: str,
    at: datetime,
    item_id: str,
    *,
    url: str | None = None,
) -> None:
    async with factory() as session:
        await observe_item(
            session,
            store,
            source,
            IncomingItem(title=title, source_item_id=item_id, url=url),
            Fetch(f"https://{source}.example.com/feed.xml", at, 200, b"<x/>"),
        )
        await session.commit()


async def docs(factory: Factory, since: datetime = T0 - timedelta(hours=1), **kwargs):  # type: ignore[no-untyped-def]
    async with factory() as session:
        return await load_docs(session, since, **kwargs)


async def test_a_story_told_by_three_publishers_is_one_group_and_the_site_is_evidence(
    factory: Factory, store: RawArtifactStore
) -> None:
    await sources(factory)
    for n, source in enumerate(SOURCES):
        await observe(
            factory,
            store,
            source,
            STORY,
            T0 + timedelta(minutes=7 * n),
            f"i-{n}",
            url=f"https://news.{source}.example.com/2026/10/19/acme?utm_source=x",
        )
    await observe(factory, store, "wire_a", OTHER, T0 + timedelta(minutes=30), "i-other")
    loaded = await docs(factory)
    assert len(loaded) == 4
    assert {d.host for d in loaded if d.title == STORY} == {
        f"news.{s}.example.com" for s in SOURCES
    }
    assert [d for d in loaded if d.title == OTHER][0].host is None
    result = cluster(loaded)
    assert len(result.groups) == 1
    assert {d.source_id for d in result.groups[0]} == set(SOURCES)
    assert {d.title for d in result.groups[0]} == {STORY}
    assert result.possible == []


async def test_the_headline_compared_is_the_one_first_seen_not_a_later_edit(
    factory: Factory, store: RawArtifactStore
) -> None:
    await sources(factory)
    await observe(factory, store, "wire_a", STORY, T0, "i-1")
    await observe(factory, store, "wire_a", OTHER, T0 + timedelta(hours=2), "i-1")  # edited
    await observe(factory, store, "outlet_b", STORY, T0 + timedelta(minutes=5), "i-2")
    async with factory() as session:
        revisions = (
            await session.execute(select(func.count()).select_from(NewsRevision))
        ).scalar_one()
        assert revisions == 3  # the edit is on record; it is just not what is compared
    loaded = await docs(factory)
    assert sorted(d.title for d in loaded) == [STORY, STORY]
    assert len(cluster(loaded).groups) == 1


async def test_only_items_first_seen_inside_the_window_are_read_and_the_newest_when_capped(
    factory: Factory, store: RawArtifactStore
) -> None:
    await sources(factory)
    for n in range(6):
        await observe(
            factory, store, SOURCES[n % 3], f"{STORY} {n}", T0 + timedelta(hours=n), f"i-{n}"
        )
    inside = await docs(factory, T0 + timedelta(hours=1), until=T0 + timedelta(hours=4))
    assert sorted(d.title for d in inside) == [f"{STORY} {n}" for n in (1, 2, 3, 4)]
    capped = await docs(factory, T0, limit=2)
    assert sorted(d.title for d in capped) == [f"{STORY} 4", f"{STORY} 5"]
    assert await docs(factory, T0 + timedelta(days=1)) == []


async def test_the_filing_bridges_items_are_not_compared(
    factory: Factory, store: RawArtifactStore
) -> None:
    await sources(factory)
    await observe(factory, store, "sec_filings", STORY, T0, "f-1")
    await observe(factory, store, "wire_a", STORY, T0, "i-1")
    assert [d.source_id for d in await docs(factory)] == ["wire_a"]


async def test_the_type_and_companies_of_the_event_an_item_started_decide_who_it_is_about(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await sources(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    await register(factory, issuer=ids.target_issuer, name="Target Corporation")
    await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    await headline(factory, store, f"{ACTION} against Target Corporation", 2)
    await run(factory, T0 + timedelta(minutes=5))
    loaded = {d.title: d for d in await docs(factory, T0 - timedelta(days=1))}
    acme = loaded[f"{ACTION} against Acme Robotics Inc."]
    target = loaded[f"{ACTION} against Target Corporation"]
    assert acme.event_type and acme.event_type == target.event_type
    assert str(ids.acme_issuer) in acme.entities
    assert str(ids.target_issuer) in target.entities
    assert acme.entities.isdisjoint(target.entities)
    # the same words about different companies: different events, however alike the text
    assert score_pair(acme, target).verdict is Verdict.DISTINCT


async def test_a_link_a_person_retracted_no_longer_says_who_an_item_is_about(
    factory: Factory, store: RawArtifactStore
) -> None:
    ids = await registry(factory)
    await sources(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    event_id = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    await run(factory, T0 + timedelta(minutes=5))
    before = (await docs(factory, T0 - timedelta(days=1)))[0]
    assert str(ids.acme_issuer) in before.entities
    async with factory() as session:
        links = (
            (
                await session.execute(
                    select(EventEntityLink).where(EventEntityLink.event_id == event_id)
                )
            )
            .scalars()
            .all()
        )
        assert links
        for link in links:
            await retract_link(
                session, link.link_id, note="wrong company", now=T0 + timedelta(minutes=9)
            )
        await session.commit()
    after = (await docs(factory, T0 - timedelta(days=1)))[0]
    assert after.entities == frozenset()
    assert after.event_type == before.event_type


async def test_the_command_reports_groups_and_possible_pairs_and_changes_nothing(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await sources(factory)
    now = datetime.now(UTC)
    for n, source in enumerate(SOURCES):
        await observe(factory, store, source, STORY, now - timedelta(hours=2 - n), f"i-{n}")
    reworded = "Acme Corp said it expects full-year adjusted earnings per share to rise as demand"
    await observe(
        factory, store, "wire_a", reworded + " is strong", now - timedelta(hours=1), "p-1"
    )
    await observe(
        factory, store, "outlet_b", reworded + " stays strong", now - timedelta(hours=1), "p-2"
    )
    await observe(factory, store, "outlet_c", OTHER, now - timedelta(days=5), "old-1")
    await observe(factory, store, "outlet_c", OTHER + " again", now - timedelta(hours=60), "mid-1")
    await observe(
        factory,
        store,
        "outlet_c",
        "Initech Ltd plans to open a new plant in Ohio",
        now + timedelta(hours=1),
        "skew-1",
    )
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(),
    )

    async def cli(*argv: str) -> tuple[int, str]:
        args = root_cli.build_parser().parse_args(["news", *argv])
        code = await asyncio.to_thread(args.func, args)
        return code, capsys.readouterr().out

    async def counts() -> tuple[int, int]:
        async with factory() as session:
            items = (await session.execute(select(func.count()).select_from(NewsItem))).scalar_one()
            events = (
                await session.execute(select(func.count()).select_from(MarketEvent))
            ).scalar_one()
        return items, events

    before = await counts()
    code, out = await cli("duplicates")
    assert code == 0
    assert "compared 5 item(s) first seen in the last 48 hour(s)" in out
    assert "1 group(s) of certain duplicates" in out
    assert "group 1: 3 items from 3 source(s)" in out
    assert "(--possible lists them)" in out  # and the one five days old was outside the window

    code, out = await cli("duplicates", "--possible", "--hours", "200")
    assert code == 0
    assert "compared 7 item(s)" in out  # the old ones are inside 200 hours; the skewed is not
    assert "1 doubtful pair(s)" in out
    assert re.search(r"possible \(0\.\d\d; text 0\.\d\d is below 0\.8\):", out)

    code, out = await cli("--json", "duplicates", "--possible")
    assert code == 0
    report = json.loads(out)
    assert report["compared"] == 5
    assert report["truncated"] is False
    assert report["window_hours"] == 48
    assert [len(g) for g in report["groups"]] == [3]
    assert {item["title"] for item in report["groups"][0]} == {STORY}
    assert len(report["possible"]) == 1
    assert 0.6 <= report["possible"][0]["similarity"] < 0.8
    assert "below 0.8" in report["possible"][0]["why"][0]
    assert {report["possible"][0]["a"]["source"], report["possible"][0]["b"]["source"]} == {
        "wire_a",
        "outlet_b",
    }
    assert await counts() == before  # it only reports

    with monkeypatch.context() as limited:
        limited.setattr(duplicates, "MAX_CANDIDATES", 1)
        code, out = await cli("--json", "duplicates")
        assert json.loads(out)["complete"] is False
        code, out = await cli("duplicates")
        assert "the search stopped early" in out
    code, out = await cli("--json", "duplicates")
    assert json.loads(out)["complete"] is True

    with monkeypatch.context() as capped:
        capped.setattr(duplicates, "MAX_DOCS", 3)
        code, out = await cli("--json", "duplicates")
        assert json.loads(out)["truncated"] is True
        assert json.loads(out)["compared"] == 3
        code, out = await cli("duplicates")
        assert "only the newest 3 items were compared" in out

    code, out = await cli("duplicates", "--hours", "0")
    assert code == 2
    assert "at least 1" in out
