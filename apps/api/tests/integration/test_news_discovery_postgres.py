"""Discovery on real PostgreSQL, against a scripted GDELT (M9.8, M9.30, M9.37).

The server is an ``httpx.MockTransport``: nothing here touches the network. The rules under test: a
query is audited and its limits hold in the database too; a cycle asks the due queries highest class
first with a gap between requests and inside a time budget; what comes back is stored as leads
(flagged, metadata only, never an event); a bad answer or a refusal stops only its own query; a
query runs again only when its interval has passed; research is last and least; and a poll cycle
asks the official feeds before it asks GDELT.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import trading_platform.db.models  # noqa: F401
import trading_platform.instruments.models  # noqa: F401
from tests.integration.conftest import Factory
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news.collector import PollOutcome
from trading_platform.news.discovery import (
    HOST,
    DiscoveryError,
    add_query,
    ensure_discovery_source,
    list_queries,
    query_url,
    run_discovery,
    set_enabled,
)
from trading_platform.news.event_typing import type_items
from trading_platform.news.models import (
    MarketEvent,
    NewsDiscoveryQuery,
    NewsIngestionRun,
    NewsItem,
    NewsSource,
    RawNewsObservation,
    SourceCursor,
)
from trading_platform.news.registry import NewsConfig, sync_sources

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
FEEDS = "https://feeds.example.org/press.xml"
CONFIG = NewsConfig.model_validate(
    {
        "version": 1,
        "user_agent": "agici-research/0.1 (test)",
        "sources": [
            {
                "source_id": "fed",
                "display_name": "Federal Reserve",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": FEEDS}],
            }
        ],
    }
)
RSS = (
    b"<rss><channel><title>Press</title><item><title>Official statement</title><guid>g1</guid>"
    b"<link>https://feeds.example.org/p/1</link></item></channel></rss>"
)


def article(n: int, title: str | None = None) -> dict[str, str]:
    return {
        "url": f"https://news.example.com/story-{n}",
        "title": title or f"Story number {n}",
        "seendate": "20261019T113000Z",
        "domain": "news.example.com",
        "language": "English",
        "sourcecountry": "United States",
    }


class Clock:
    """A clock that moves only when something sleeps, so a gap and a budget can be seen."""

    def __init__(self, start: datetime = T0) -> None:
        self.t = start
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += timedelta(seconds=seconds)


class Gdelt:
    """Answers by the terms asked; records every request, with the clock's time."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.requests: list[tuple[datetime, str, dict[str, list[str]]]] = []
        self.answers: dict[str, httpx.Response] = {}
        self.default = httpx.Response(200, json={"articles": [article(1)]})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = parse_qs(urlsplit(str(request.url)).query)
        self.requests.append((self.clock.now(), request.url.host, params))
        if request.url.host != HOST:
            return httpx.Response(200, content=RSS, headers={"Content-Type": "application/xml"})
        terms = params["query"][0]
        for key, response in self.answers.items():
            if key in terms:
                return response
        return self.default

    @property
    def terms(self) -> list[str]:
        return [params["query"][0] for _t, host, params in self.requests if host == HOST]


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def queries(factory: Factory, *specs: tuple[str, str]) -> list[NewsDiscoveryQuery]:
    made = []
    async with factory() as session:
        for query_class, terms in specs:
            made.append(
                await add_query(
                    session,
                    query_class=query_class,
                    terms=terms,
                    origin="AI" if query_class == "AI_RESEARCH" else "PERSON",
                    max_records=20,
                    interval_minutes=60,
                    now=T0 - timedelta(days=1),
                )
            )
        await session.commit()
    return made


async def cycle(
    factory: Factory, store: RawArtifactStore, server: Gdelt, clock: Clock, **kwargs: object
):  # type: ignore[no-untyped-def]
    async with HttpDirectoryFetcher(
        allowed_hosts={HOST}, user_agent="test-agent", transport=httpx.MockTransport(server)
    ) as fetcher:
        return await run_discovery(
            factory, store, fetcher, clock=clock, sleep=clock.sleep, **kwargs
        )  # type: ignore[arg-type]


async def audit(factory: Factory, operation: str) -> list[AuditEvent]:
    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.category == "news", AuditEvent.operation == operation
                    )
                )
            ).scalars()
        )


# ---- the queries ---------------------------------------------------------------------------


async def test_a_query_is_audited_listed_and_never_a_duplicate(factory: Factory) -> None:
    (made,) = await queries(factory, ("MACRO", '"Federal Reserve"'))
    (event,) = await audit(factory, "discovery_query_added")
    assert event.resource_id == str(made.query_id)
    assert event.metadata_["query_class"] == "MACRO"
    assert event.metadata_["origin"] == "PERSON"
    async with factory() as session:
        assert [q.query_id for q in await list_queries(session)] == [made.query_id]
        with pytest.raises(DiscoveryError, match="already exists"):
            await add_query(
                session, query_class="MACRO", terms='"Federal  Reserve"', now=T0
            )  # spaces tidied: the same query
        # the same words in another class, or with a domain, are different questions
        await add_query(session, query_class="WATCHLIST", terms='"Federal Reserve"', now=T0)
        await add_query(
            session, query_class="MACRO", terms='"Federal Reserve"', domain="reuters.com", now=T0
        )
        with pytest.raises(DiscoveryError, match="already exists"):
            await add_query(
                session,
                query_class="MACRO",
                terms='"Federal Reserve"',
                domain="REUTERS.com",
                now=T0,
            )


async def test_the_rules_for_an_ai_hold(factory: Factory) -> None:
    async with factory() as session:
        with pytest.raises(DiscoveryError, match="only add queries of the AI_RESEARCH class"):
            await add_query(session, query_class="PORTFOLIO", terms="Acme", origin="AI", now=T0)
        with pytest.raises(DiscoveryError, match="at most 50"):
            await add_query(
                session,
                query_class="AI_RESEARCH",
                terms="Acme",
                origin="AI",
                max_records=51,
                now=T0,
            )
        with pytest.raises(DiscoveryError, match="every 60 minutes"):
            await add_query(
                session,
                query_class="AI_RESEARCH",
                terms="Acme",
                origin="AI",
                interval_minutes=30,
                now=T0,
            )
        with pytest.raises(DiscoveryError, match="at most 24 hours"):
            await add_query(
                session, query_class="AI_RESEARCH", terms="Acme", origin="AI", timespan="3d", now=T0
            )
        for n in range(10):
            await add_query(
                session,
                query_class="AI_RESEARCH",
                terms=f"Topic{n}",
                origin="AI",
                max_records=10,
                now=T0,
            )
        with pytest.raises(DiscoveryError, match="already 10 active"):
            await add_query(
                session, query_class="AI_RESEARCH", terms="Topic10", origin="AI", now=T0
            )
        # a person is not held to the AI's limits
        await add_query(
            session, query_class="AI_RESEARCH", terms="A person's idea", max_records=200, now=T0
        )


async def test_every_other_refusal_is_a_discovery_error_and_writes_nothing(
    factory: Factory,
) -> None:
    async with factory() as session:
        for kwargs, message in (
            ({"query_class": "NOPE", "terms": "Acme"}, "the class is one of"),
            ({"query_class": "MACRO", "terms": "news"}, "names nothing in particular"),
            ({"query_class": "MACRO", "terms": "Acme", "timespan": "30d"}, "look-back"),
            ({"query_class": "MACRO", "terms": "Acme", "max_records": 0}, "1 to 250"),
            ({"query_class": "MACRO", "terms": "Acme", "max_records": 251}, "1 to 250"),
            ({"query_class": "MACRO", "terms": "Acme", "interval_minutes": 14}, "15 minutes"),
            ({"query_class": "MACRO", "terms": "Acme", "origin": "ROBOT"}, "origin"),
            ({"query_class": "MACRO", "terms": "Acme", "domain": "nope"}, "host name"),
            ({"query_class": "MACRO", "terms": "Acme", "note": "x" * 501}, "at most 500"),
        ):
            with pytest.raises(DiscoveryError, match=message):
                await add_query(session, now=T0, **kwargs)  # type: ignore[arg-type]
        with pytest.raises(DiscoveryError, match="time zone"):
            await add_query(
                session,
                query_class="MACRO",
                terms="Acme",
                now=datetime(2026, 1, 1),  # noqa: DTZ001
            )
    assert await audit(factory, "discovery_query_added") == []
    async with factory() as session:
        assert await list_queries(session) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"query_class": "PORTFOLIO", "origin": "AI"},
        {"interval_minutes": 14},
        {"max_records": 251},
        {"max_records": 0},
        {"timespan": "7d"},
        {"query_class": "BOGUS"},
        {"origin": "ROBOT"},
        {"query_text": "  "},
        {"query_text": "x" * 201},
        {"enabled": False},  # switched off with no time it happened
    ],
)
async def test_the_database_itself_refuses_what_the_code_refuses(
    factory: Factory, bad: dict[str, object]
) -> None:
    fields: dict[str, object] = {
        "query_id": uuid.uuid4(),
        "query_class": "MACRO",
        "query_text": "Federal Reserve",
        "timespan": "24h",
        "max_records": 50,
        "interval_minutes": 60,
        "origin": "PERSON",
        "enabled": True,
        **bad,
    }
    async with factory() as session:
        session.add(NewsDiscoveryQuery(**fields))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_the_database_keeps_one_row_per_question_even_without_a_domain(
    factory: Factory,
) -> None:
    def row(domain: str | None) -> NewsDiscoveryQuery:
        return NewsDiscoveryQuery(
            query_id=uuid.uuid4(),
            query_class="MACRO",
            query_text="Federal Reserve",
            domain=domain,
            timespan="24h",
            max_records=50,
            interval_minutes=60,
            origin="PERSON",
        )

    async with factory() as session:
        session.add(row(None))
        await session.commit()
        session.add(row("ft.com"))
        await session.commit()
        session.add(row(None))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_a_query_is_switched_off_and_on_with_a_note_and_never_deleted(
    factory: Factory,
) -> None:
    (made,) = await queries(factory, ("MACRO", "Federal Reserve"))
    async with factory() as session:
        row = await set_enabled(session, made.query_id, enabled=False, note="too noisy", now=T0)
        assert (row.enabled, row.disabled_note, row.disabled_at) == (False, "too noisy", T0)
        with pytest.raises(DiscoveryError, match="already off"):
            await set_enabled(session, made.query_id, enabled=False, note="again", now=T0)
        with pytest.raises(DiscoveryError, match="say why"):
            await set_enabled(session, made.query_id, enabled=True, note="  ", now=T0)
        with pytest.raises(DiscoveryError, match="no query"):
            await set_enabled(session, uuid.uuid4(), enabled=True, note="x", now=T0)
        row = await set_enabled(
            session, made.query_id, enabled=True, note="needed again", now=T0 + timedelta(hours=1)
        )
        assert (row.enabled, row.disabled_note, row.disabled_at) == (True, None, None)
        await session.commit()
    changes = await audit(factory, "discovery_query_changed")
    assert [c.metadata_["enabled"] for c in sorted(changes, key=lambda e: e.occurred_at)] == [
        False,
        True,
    ]
    async with factory() as session:
        assert len(await list_queries(session)) == 1


async def test_a_switched_off_query_is_not_asked_and_neither_is_a_switched_off_source(
    factory: Factory, store: RawArtifactStore
) -> None:
    (made,) = await queries(factory, ("MACRO", "Federal Reserve"))
    async with factory() as session:
        await set_enabled(session, made.query_id, enabled=False, note="paused", now=T0)
        await session.commit()
    clock = Clock()
    server = Gdelt(clock)
    assert await cycle(factory, store, server, clock) == []
    async with factory() as session:
        await set_enabled(session, made.query_id, enabled=True, note="back", now=T0)
        source = await session.get(NewsSource, "gdelt")
        assert source is not None
        source.enabled = False  # the owner switched discovery off
        await session.commit()
    assert await cycle(factory, store, server, clock) == []
    assert server.requests == []


# ---- a cycle -------------------------------------------------------------------------------


async def test_a_cycle_asks_highest_class_first_with_a_gap_and_stores_leads_not_events(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(
        factory,
        ("AI_RESEARCH", "Topic research"),
        ("MACRO", "Federal Reserve"),
        ("PORTFOLIO", "Acme Robotics"),
    )
    clock = Clock()
    server = Gdelt(clock)
    server.answers["Federal Reserve"] = httpx.Response(
        200,
        json={
            "articles": [
                article(2, "Federal Reserve Board announces enforcement action against Acme"),
                article(3),
            ]
        },
    )
    server.answers["Topic research"] = httpx.Response(200, json={"articles": [article(9)]})
    entries = await cycle(factory, store, server, clock)

    assert [e.query.query_class for e in entries] == ["PORTFOLIO", "MACRO", "AI_RESEARCH"]
    assert server.terms == ["Acme Robotics", "Federal Reserve", "Topic research"]
    assert all(e.result.outcome is PollOutcome.OK for e in entries)
    asked = [t for t, host, _p in server.requests]
    assert [(b - a).total_seconds() for a, b in zip(asked, asked[1:], strict=False)] == [5.0, 5.0]
    assert clock.sleeps[:2] == [5.0, 5.0]

    async with factory() as session:
        items = list((await session.execute(select(NewsItem).order_by(NewsItem.title))).scalars())
        assert {i.source_id for i in items} == {"gdelt"}
        assert {i.authority_class for i in items} == {"NEWS_AGGREGATOR"}
        by_url = {i.canonical_url: i for i in items}
        assert len(by_url) == 4  # story-1, 2, 3 and 9
        # the item found by the MACRO query is a lead; the AI's is also a candidate
        macro = by_url["https://news.example.com/story-2"]
        assert {"DISCOVERY", "DISCOVERY_MACRO"} <= set(macro.flags)
        assert "RESEARCH_CANDIDATE" not in macro.flags
        candidate = next(i for i in items if "RESEARCH_CANDIDATE" in i.flags)
        assert "DISCOVERY_AI_RESEARCH" in candidate.flags
        # the headline that looks like an official action is not turned into an event
        await type_items(session, CONFIG)
        await session.commit()
        assert (
            await session.execute(select(func.count()).select_from(MarketEvent))
        ).scalar_one() == 0
        observations = (await session.execute(select(RawNewsObservation))).scalars().all()
        assert {o.fetched_url for o in observations} == {
            query_url(e.query) for e in entries
        }  # the observation names the question that found it
        assert all(len(o.fetched_url) < 500 for o in observations)
        assert {o.content_type for o in observations} == {"application/json"}


async def test_what_is_found_keeps_gdelts_time_as_a_claim_and_ours_as_the_time_that_counts(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(factory, ("MACRO", "Federal Reserve"))
    clock = Clock()
    server = Gdelt(clock)
    await cycle(factory, store, server, clock)
    async with factory() as session:
        (item,) = (await session.execute(select(NewsItem))).scalars().all()
    assert item.first_observed_at == T0  # when this system saw it
    assert item.published_at == datetime(2026, 10, 19, 11, 30, tzinfo=UTC)  # GDELT's claim
    assert item.published_at_original == "2026-10-19T11:30:00Z"
    assert item.published_at_confidence == "EXPLICIT_OFFSET"
    assert item.summary == "news.example.com · English · United States"


async def test_a_query_runs_again_only_when_its_whole_interval_has_passed(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(factory, ("MACRO", "Federal Reserve"))
    clock = Clock()
    server = Gdelt(clock)
    assert len(await cycle(factory, store, server, clock)) == 1
    assert await cycle(factory, store, server, clock) == []  # nothing is due
    clock.t += timedelta(minutes=59, seconds=54)  # five seconds were slept in the first cycle
    assert await cycle(factory, store, server, clock) == []
    clock.t += timedelta(seconds=10)
    assert len(await cycle(factory, store, server, clock)) == 1
    assert len(server.requests) == 2
    forced = await cycle(factory, store, server, clock, force=True)
    assert len(forced) == 1 and len(server.requests) == 3


async def test_a_cycle_runs_a_few_queries_and_the_rest_wait_for_the_next(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(factory, *(("WATCHLIST", f"Company{n}") for n in range(8)))
    clock = Clock()
    server = Gdelt(clock)
    assert len(await cycle(factory, store, server, clock)) == 6
    assert len(await cycle(factory, store, server, clock)) == 2  # the two that were not reached
    assert len(await cycle(factory, store, server, clock)) == 0
    assert sorted(server.terms) == sorted(f"Company{n}" for n in range(8))


async def test_a_cycle_stops_at_its_time_budget_so_it_never_holds_up_the_official_feeds(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(factory, *(("WATCHLIST", f"Company{n}") for n in range(5)))
    clock = Clock()
    server = Gdelt(clock)
    entries = await cycle(factory, store, server, clock, budget=timedelta(seconds=11))
    assert len(entries) == 3  # requests at 0 s, 5 s and 10 s; at 15 s the budget has passed
    assert len(await cycle(factory, store, server, clock)) == 2


async def test_the_default_budget_is_two_minutes_when_gdelt_is_slow(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(factory, *(("WATCHLIST", f"Company{n}") for n in range(6)))
    clock = Clock()
    server = Gdelt(clock)
    slow = server.__call__

    def answering_slowly(request: httpx.Request) -> httpx.Response:
        clock.t += timedelta(seconds=50)  # each answer takes 50 seconds
        return slow(request)

    async with HttpDirectoryFetcher(
        allowed_hosts={HOST},
        user_agent="test-agent",
        transport=httpx.MockTransport(answering_slowly),
    ) as fetcher:
        entries = await run_discovery(factory, store, fetcher, clock=clock, sleep=clock.sleep)
    # requests at 0 s, 50 s and 100 s; the fourth would start at 150 s, past the two minutes
    assert len(entries) == 3


async def test_a_found_headline_is_never_typed_even_if_a_feed_is_configured_for_its_address(
    factory: Factory, store: RawArtifactStore
) -> None:
    (made,) = await queries(factory, ("MACRO", "Federal Reserve"))
    clock = Clock()
    await cycle(factory, store, Gdelt(clock), clock)
    typed = NewsConfig.model_validate(
        {
            "version": 1,
            "user_agent": "agici-research/0.1 (test)",
            "sources": [
                {
                    "source_id": "fed",
                    "display_name": "Federal Reserve",
                    "authority_class": "PRIMARY_CENTRAL_BANK",
                    # a mistake in the file: the discovery question listed as a feed that "is" a
                    # kind of event
                    "feeds": [{"url": query_url(made), "default_event_type": "EARNINGS"}],
                }
            ],
        }
    )
    async with factory() as session:
        result = await type_items(session, typed)
        await session.commit()
        assert result.looked_at == 0 and result.events_created == 0
        assert (
            await session.execute(select(func.count()).select_from(MarketEvent))
        ).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(NewsItem))).scalar_one() == 1


async def test_research_runs_last_and_one_at_a_time(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(
        factory,
        *(("AI_RESEARCH", f"Idea{n}") for n in range(4)),
        ("PORTFOLIO", "Acme Robotics"),
    )
    clock = Clock()
    server = Gdelt(clock)
    entries = await cycle(factory, store, server, clock)
    assert [e.query.query_class for e in entries] == ["PORTFOLIO", "AI_RESEARCH"]
    again = await cycle(factory, store, server, clock)
    assert [e.query.query_class for e in again] == ["AI_RESEARCH"]  # research waits its turn


# ---- when GDELT misbehaves -----------------------------------------------------------------


async def test_a_bad_answer_or_a_refusal_stops_only_its_own_query(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(
        factory,
        ("PORTFOLIO", "Sentence"),
        ("ACTIVE_CHART", "Limited"),
        ("WATCHLIST", "Fine"),
    )
    clock = Clock()
    server = Gdelt(clock)
    server.answers["Sentence"] = httpx.Response(200, content=b"Your query was too short.\n")
    server.answers["Limited"] = httpx.Response(429, headers={"Retry-After": "900"})
    entries = await cycle(factory, store, server, clock)
    assert [e.result.outcome for e in entries] == [
        PollOutcome.PARSE_FAILED,
        PollOutcome.FETCH_FAILED,
        PollOutcome.OK,
    ]
    assert "too short" in (entries[0].result.error or "")
    async with factory() as session:
        runs = (await session.execute(select(NewsIngestionRun))).scalars().all()
        assert {r.source_id for r in runs} == {"gdelt"} and len(runs) == 3
        cursors = {
            c.feed_url: c for c in (await session.execute(select(SourceCursor))).scalars().all()
        }
        limited = next(c for c in cursors.values() if "Limited" in c.feed_url)
        fine = next(c for c in cursors.values() if "Fine" in c.feed_url)
        assert limited.circuit_open_until is not None and fine.circuit_open_until is None
        assert fine.last_success_at is not None
    assert entries[1].result.attempts == 1  # no waiting out a rate limit inside a cycle
    assert clock.sleeps == [5.0, 5.0]  # only the gaps between requests
    # the refused query is not asked again while its circuit is open, even when forced
    server.requests.clear()
    again = await cycle(factory, store, server, clock, force=True)
    outcomes = {e.query.query_text: e.result.outcome for e in again}
    assert outcomes == {
        "Sentence": PollOutcome.PARSE_FAILED,
        "Limited": PollOutcome.CIRCUIT_OPEN,
        "Fine": PollOutcome.OK,
    }
    assert "Limited" not in " ".join(server.terms)
    # and is asked again once the time GDELT gave has passed
    clock.t += timedelta(minutes=16)
    server.requests.clear()
    later = await cycle(factory, store, server, clock, force=True)
    assert {e.query.query_text: e.result.outcome for e in later}[
        "Limited"
    ] is PollOutcome.FETCH_FAILED
    assert "Limited" in " ".join(server.terms)


async def test_the_same_link_found_twice_is_one_item(
    factory: Factory, store: RawArtifactStore
) -> None:
    await queries(factory, ("MACRO", "First topic"), ("MACRO", "Second topic"))
    clock = Clock()
    server = Gdelt(clock)  # both queries return story-1
    await cycle(factory, store, server, clock)
    async with factory() as session:
        count = (await session.execute(select(func.count()).select_from(NewsItem))).scalar_one()
    assert count == 1


# ---- with the official feeds ---------------------------------------------------------------


async def test_a_poll_cycle_asks_the_official_feeds_before_gdelt_and_a_source_filter_is_honoured(
    factory: Factory, store: RawArtifactStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with factory() as session:
        await sync_sources(session, CONFIG)
        await ensure_discovery_source(session)
        await session.commit()
    await queries(factory, ("MACRO", "Federal Reserve"))
    clock = Clock()
    server = Gdelt(clock)
    monkeypatch.setattr(news_cli, "_transport", httpx.MockTransport(server))

    entries = await news_cli._cycle(factory, tmp_path / "raw", CONFIG, None, True)
    assert [e.source_id for e in entries] == ["fed", "gdelt"]
    assert [host for _t, host, _p in server.requests] == ["feeds.example.org", HOST]

    # forcing every feed does not force every question: GDELT was just asked and is not due again
    server.requests.clear()
    entries = await news_cli._cycle(factory, tmp_path / "raw", CONFIG, None, True)
    assert [e.source_id for e in entries] == ["fed"]
    assert [host for _t, host, _p in server.requests] == ["feeds.example.org"]

    server.requests.clear()
    entries = await news_cli._cycle(factory, tmp_path / "raw", CONFIG, "fed", True)
    assert [e.source_id for e in entries] == ["fed"]
    assert [host for _t, host, _p in server.requests] == ["feeds.example.org"]

    server.requests.clear()
    entries = await news_cli._cycle(factory, tmp_path / "raw", CONFIG, "gdelt", True)
    assert [e.source_id for e in entries] == ["gdelt"]
    assert [host for _t, host, _p in server.requests] == [HOST]
    assert json.dumps([e.result.outcome.value for e in entries]) == '["OK"]'


# ---- the commands --------------------------------------------------------------------------


async def test_the_commands_add_list_switch_and_run_queries(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import asyncio

    from trading_platform import cli as root_cli

    config_file = tmp_path / "news_sources.yaml"
    config_file.write_text(
        "version: 1\nuser_agent: agici-research/0.1 (test)\nsources:\n"
        "  - source_id: fed\n    display_name: Federal Reserve\n"
        "    authority_class: PRIMARY_CENTRAL_BANK\n    feeds:\n      - url: " + FEEDS + "\n"
    )
    clock = Clock()
    server = Gdelt(clock)
    monkeypatch.setattr(news_cli, "_transport", httpx.MockTransport(server))
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(
            work(factory, tmp_path / "raw"), loop
        ).result(),
    )

    async def cli(*argv: str) -> tuple[int, str]:
        args = root_cli.build_parser().parse_args(["news", "--config", str(config_file), *argv])
        code = await asyncio.to_thread(args.func, args)
        return code, capsys.readouterr().out

    code, out = await cli("discovery", "list")
    assert code == 0 and "no discovery queries are registered" in out

    code, out = await cli(
        "--json", "discovery", "add", "--class", "MACRO", "--query", '"Federal Reserve"',
        "--domain", "Reuters.com", "--timespan", "6h", "--max-records", "25",
        "--interval-minutes", "30", "--note", "the policy rate",
    )  # fmt: skip
    assert code == 0
    added = json.loads(out)
    assert (added["class"], added["domain"], added["timespan"], added["max_records"]) == (
        "MACRO",
        "reuters.com",
        "6h",
        25,
    )
    assert added["origin"] == "PERSON" and added["enabled"] is True

    for argv, message in (
        (("--class", "MACRO", "--query", "news"), "names nothing in particular"),
        (("--class", "MACRO", "--query", "domainis:reuters.com"), "set by the fields"),
        (("--class", "MACRO", "--query", "Acme", "--max-records", "999"), "1 to 250"),
        (("--class", "MACRO", "--query", "Acme", "--interval-minutes", "5"), "15 minutes"),
        (("--class", "PORTFOLIO", "--query", "Acme", "--origin", "AI"), "only add queries of"),
        (
            ("--class", "MACRO", "--query", '"Federal Reserve"', "--domain", "reuters.com"),
            "already exists",
        ),
    ):  # fmt: skip
        code, out = await cli("discovery", "add", *argv)
        assert code == 2 and message in out, (argv, out)

    code, out = await cli("discovery", "add", "--class", "PORTFOLIO", "--query", "Acme Robotics")
    assert code == 0 and "registered:" in out and "audited" in out
    code, out = await cli("discovery", "list")
    assert code == 0
    assert "MACRO" in out and "@reuters.com" in out and "6h, 25 max, every 30 min" in out
    assert out.index("MACRO") < out.index("PORTFOLIO")  # in the order they were made

    code, out = await cli("discovery", "run", "--force")
    assert code == 0 and "PORTFOLIO" in out.split("MACRO")[0]  # highest class first
    assert out.count("OK") == 2
    assert server.terms == ["Acme Robotics", '"Federal Reserve" domainis:reuters.com']

    server.requests.clear()
    code, out = await cli("discovery", "run")
    assert code == 0 and "nothing is due" in out and server.requests == []
    code, out = await cli("discovery", "run", "--force", "--class", "MACRO")
    assert code == 0 and "MACRO" in out and "PORTFOLIO" not in out

    macro = added["query_id"]
    code, out = await cli("discovery", "disable", macro, "--note", "too noisy")
    assert code == 0 and f"disabled: {macro}" in out
    code, out = await cli("discovery", "disable", macro, "--note", "again")
    assert code == 2 and "already off" in out
    code, out = await cli("discovery", "list")
    assert "OFF" in out
    server.requests.clear()
    code, out = await cli("discovery", "run", "--force", "--class", "MACRO")
    assert code == 0 and "nothing is due" in out and server.requests == []
    code, out = await cli("discovery", "enable", macro, "--note", "needed")
    assert code == 0 and f"enabled: {macro}" in out
    code, out = await cli("discovery", "enable", "not-a-uuid", "--note", "x")
    assert code == 2

    server.answers["Federal Reserve"] = httpx.Response(200, content=b"Query too short.")
    code, out = await cli("discovery", "run", "--force", "--class", "MACRO")
    assert code == 1 and "PARSE_FAILED" in out and "Query too short" in out

    code, out = await cli("poll", "--source", "gdelt", "--force")
    assert code == 1 or code == 0
    code, out = await cli("poll", "--source", "nope")
    assert code == 2 and "no source" in out
