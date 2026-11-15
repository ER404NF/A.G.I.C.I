"""The M9 doctor on real PostgreSQL (M9.45).

A gate is only worth its PASS if breaking the rule turns it red. So: one healthy world where
nothing fails, and then, one rule at a time, the stored data is damaged the way a bug or a bad
edit would damage it, and the line that guards that rule must say FAIL (or WARN where the data is
fine but needs action). The unbuilt gates must say NOT BUILT, never PASS.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy import text

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_normalize_postgres import ACC_Q2, load_world
from tests.integration.test_news_filing_events_postgres import add_instruments, bridge
from trading_platform import cli as root_cli
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news.corrections import record_status
from trading_platform.news.discovery import add_query, ensure_discovery_source
from trading_platform.news.doctor import NOT_BUILT, Check, Context, State, exit_code, run_doctor
from trading_platform.news.domain.identity import SameItem
from trading_platform.news.domain.timestamps import TimeConfidence, normalize_timestamp
from trading_platform.news.filing_events import event_id_for
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.models import MarketEvent, NewsItem
from trading_platform.news.registry import NewsConfig, sync_sources

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
SOON = datetime(2027, 6, 1, tzinfo=UTC)  # after every filing and every feed item below

CONFIG = NewsConfig.model_validate(
    {
        "version": 1,
        "user_agent": "agici-research/0.1 (test)",
        "sources": [
            {
                "source_id": "fed_press",
                "display_name": "Federal Reserve press releases",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "copyright_policy": "STORE_PAYLOAD",
                "terms_note": "public feed, reviewed for the test",
                "feeds": [{"url": "https://fed.example.gov/press.xml"}],
            },
            {
                "source_id": "ecb_press",
                "display_name": "ECB press",
                "authority_class": "PRIMARY_CENTRAL_BANK",
                "feeds": [{"url": "https://ecb.example.eu/press.xml"}],
            },
            {
                "source_id": "bls_releases",
                "display_name": "BLS releases",
                "authority_class": "PRIMARY_STATISTICS",
                "feeds": [{"url": "https://bls.example.gov/latest.xml"}],
            },
        ],
    }
)


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def doctor(
    factory: Factory,
    store: RawArtifactStore,
    config: NewsConfig | None = CONFIG,
    error: str | None = None,
) -> dict[str, Check]:
    async with factory() as session:
        checks = await run_doctor(Context(session, store, config, error, SOON))
    return {c.name: c for c in checks}


async def sql(factory: Factory, statement: str, **params: object) -> None:
    async with factory() as session:
        await session.execute(text(statement), params)
        await session.commit()


async def healthy_world(factory: Factory, store: RawArtifactStore) -> uuid.UUID:
    """Filings bridged (with an instrument), a synced registry, a feed item that was edited, and a
    retraction a person recorded."""

    issuer_id = await load_world(factory, store)
    await add_instruments(factory, issuer_id, (date(2026, 1, 1), None))
    await bridge(factory, store)
    async with factory() as session:
        await sync_sources(session, CONFIG)
        first = await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(
                title="FOMC statement",
                source_item_id="f-1",
                url="https://fed.example.gov/a?utm_source=feed",
                published_at="Mon, 19 Oct 2026 11:55:00 GMT",
            ),
            Fetch("https://fed.example.gov/press.xml", T0, 200, b"<feed>one</feed>"),
        )
        await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(
                title="FOMC statement, revised",
                source_item_id="f-1",
                url="https://fed.example.gov/a",
                published_at="Mon, 19 Oct 2026 11:55:00 GMT",
            ),
            Fetch(
                "https://fed.example.gov/press.xml", T0 + timedelta(minutes=20), 200, b"<f>2</f>"
            ),
        )
        await record_status(
            session,
            first.news_id,
            "CORRECTED",
            note="The Fed corrected the wording.",
            observed_at=T0 + timedelta(minutes=40),
        )
        await session.commit()
    return issuer_id


def states(checks: dict[str, Check]) -> dict[str, str]:
    return {name: c.state.value for name, c in checks.items()}


async def test_a_healthy_world_has_no_failures_and_the_unbuilt_gates_say_so(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    checks = await doctor(factory, store)
    assert [n for n, c in checks.items() if c.state is State.FAIL] == []
    for name in (
        "immutable observations",
        "timestamp normalization",
        "first-observed semantics",
        "revision chains",
        "URL normalization",
        "exact dedupe",
        "SEC filings bridge",
        "entity resolution",
        "events and their items",
        "replay",
        "scheduled events",
        "event types",
        "corrections/retractions",
        "taxonomy",
        "REST API",
        "anti-lookahead",
        "parser security",
        "fetch guard",
        "near-duplicate regression",
        "event clustering regression",
        "load/soak",
        "GDELT discovery",
    ):
        assert checks[name].state in (State.PASS, State.WARN), (name, checks[name])
    assert checks["near-duplicate regression"].state is State.PASS
    assert "none was called a duplicate" in checks["near-duplicate regression"].detail
    assert checks["event clustering regression"].state is State.PASS
    assert "or from a doubtful pair" in checks["event clustering regression"].detail
    assert checks["load/soak"].state is State.PASS
    assert "10,000-item feed parsed" in checks["load/soak"].detail
    assert "RUN_LOAD_TESTS=1" in checks["load/soak"].detail
    assert checks["SEC filings bridge"].state is State.PASS  # the filings were all bridged
    assert "1 recorded change" in checks["corrections/retractions"].detail
    # the feeds were never polled: the adapters say so instead of passing
    assert (
        checks["Fed adapter"].state is State.WARN and "never read" in checks["Fed adapter"].detail
    )
    # nothing that does not exist is allowed to look like it passes
    for name, _what in NOT_BUILT:
        assert checks[name].state is State.NOT_BUILT, name
    assert checks["news UI"].state is State.SKIPPED
    assert checks["chart markers"].state is State.SKIPPED  # built, but checked in the browser
    assert exit_code(list(checks.values())) == 0


@pytest.mark.parametrize(
    ("gate", "target", "broken", "message"),
    [
        (
            "timestamp normalization",
            "normalize_timestamp",
            lambda text, **_: SimpleNamespace(
                utc=datetime(2026, 7, 1, 12, 0, tzinfo=UTC),
                confidence=TimeConfidence.EXPLICIT_OFFSET,
            ),
            "a time with no zone was given a UTC value",
        ),
        (
            "timestamp normalization",
            "normalize_timestamp",
            lambda text, declared_timezone=None, **kw: normalize_timestamp(text, **kw),
            "a declared zone in summer converts wrongly",
        ),
        (
            "timestamp normalization",
            "normalize_timestamp",
            lambda text, declared_timezone=None, **kw: normalize_timestamp(text, **kw),
            "a declared zone in winter converts wrongly",
        ),
        (
            "URL normalization",
            "canonicalize_url",
            lambda raw: SimpleNamespace(url=raw),
            "was accepted",
        ),
        (
            "exact dedupe",
            "resolve_item",
            lambda *a, **k: SimpleNamespace(verdict=SameItem.BY_SOURCE_ITEM_ID),
            "another source's item was taken for the same item",
        ),
        (
            "anti-lookahead",
            "assert_no_lookahead",
            lambda *a, **k: None,
            "was accepted",
        ),
        (
            "parser security",
            "parse_feed",
            lambda *a, **k: None,
            "was parsed",
        ),
    ],
)
async def test_a_gate_that_runs_the_code_fails_when_the_code_stops_keeping_its_rule(
    factory: Factory,
    store: RawArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
    gate: str,
    target: str,
    broken: object,
    message: str,
) -> None:
    from trading_platform.news import doctor as module

    monkeypatch.setattr(module, target, broken)
    checks = await doctor(factory, store)
    assert checks[gate].state is State.FAIL, checks[gate]
    assert message in checks[gate].detail


async def test_the_fetch_guard_gate_fails_when_a_private_address_is_taken_for_a_public_one(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.data_sources import url_guard

    monkeypatch.setattr(url_guard, "is_public_address", lambda *a, **k: True)
    checks = await doctor(factory, store)
    assert checks["fetch guard"].state is State.FAIL, checks["fetch guard"]
    assert "was taken for a public address" in checks["fetch guard"].detail


async def test_the_fetch_guard_gate_fails_when_the_decoded_size_limit_stops_working(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.data_sources import directory_fetch

    monkeypatch.setattr(directory_fetch, "MAX_BYTES", 10**12)
    monkeypatch.setattr(directory_fetch.HttpDirectoryFetcher, "__init__", _unbounded_fetcher_init)
    checks = await doctor(factory, store)
    assert checks["fetch guard"].state is State.FAIL, checks["fetch guard"]
    assert "expands past the limit was accepted" in checks["fetch guard"].detail


def _unbounded_fetcher_init(self, **kwargs):  # type: ignore[no-untyped-def]
    """A fetcher that ignores the byte limit it is given: what a regression would look like."""

    import httpx

    self._client = httpx.AsyncClient(transport=kwargs["transport"], follow_redirects=False)
    self._hosts = {h.lower() for h in kwargs["allowed_hosts"]}
    self._user_agent = kwargs["user_agent"]
    self._max_bytes = 10**12
    self._allow_http = False
    self._guard = kwargs.get("guard")


async def discovery_world(factory: Factory, store: RawArtifactStore) -> None:
    """Two queries (one an AI's) and one lead found by each, flagged as the code flags them."""

    async with factory() as session:
        await sync_sources(session, CONFIG)
        await ensure_discovery_source(session)
        await add_query(session, query_class="MACRO", terms='"Federal Reserve"', now=T0)
        await add_query(
            session,
            query_class="AI_RESEARCH",
            terms="Supply chain",
            origin="AI",
            max_records=10,
            now=T0,
        )
        for n, flags in enumerate(
            (
                ("DISCOVERY", "DISCOVERY_MACRO"),
                ("DISCOVERY", "DISCOVERY_AI_RESEARCH", "RESEARCH_CANDIDATE"),
            )
        ):
            await observe_item(
                session,
                store,
                "gdelt",
                IncomingItem(
                    title=f"Found {n}",
                    source_item_id=f"gdelt:{n}",
                    url=f"https://news.example.com/{n}",
                    flags=flags,
                ),
                Fetch("https://api.gdeltproject.org/q", T0, 200, b"{}"),
            )
        await session.commit()


async def test_the_discovery_gate_warns_with_no_query_and_passes_with_a_healthy_world(
    factory: Factory, store: RawArtifactStore
) -> None:
    empty = await doctor(factory, store)
    assert empty["GDELT discovery"].state is State.WARN
    assert "nothing is asked of GDELT" in empty["GDELT discovery"].detail
    await discovery_world(factory, store)
    checks = await doctor(factory, store)
    gate = checks["GDELT discovery"]
    assert gate.state is State.PASS, gate
    assert "2 query(ies), 2 on" in gate.detail and "no found item is an event" in gate.detail


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (
            "UPDATE news_items SET flags = '[]'::jsonb WHERE source_id = 'gdelt'",
            "not flagged DISCOVERY",
        ),
        (
            'UPDATE news_items SET flags = \'["DISCOVERY", "DISCOVERY_AI_RESEARCH"]\'::jsonb'
            " WHERE flags @> '[\"DISCOVERY_AI_RESEARCH\"]'::jsonb",
            "not flagged RESEARCH_CANDIDATE",
        ),
        (
            "UPDATE news_sources SET authority_class = 'PRIMARY_REGULATOR'"
            " WHERE source_id = 'gdelt'",
            "not an aggregator keeping metadata only",
        ),
        (
            "UPDATE news_sources SET copyright_policy = 'STORE_PAYLOAD' WHERE source_id = 'gdelt'",
            "not an aggregator keeping metadata only",
        ),
        (
            "UPDATE news_discovery_queries SET query_text = 'news' WHERE query_class = 'MACRO'",
            "stored query(ies) that the rules would refuse",
        ),
        (
            "UPDATE news_discovery_queries SET query_text = 'domainis:reuters.com'"
            " WHERE query_class = 'AI_RESEARCH'",
            "stored query(ies) that the rules would refuse",
        ),
    ],
)
async def test_the_discovery_gate_fails_when_a_rule_is_broken_in_the_data(
    factory: Factory, store: RawArtifactStore, damage: str, message: str
) -> None:
    await discovery_world(factory, store)
    await sql(factory, damage)
    gate = (await doctor(factory, store))["GDELT discovery"]
    assert gate.state is State.FAIL and message in gate.detail, gate


async def test_the_discovery_gate_fails_when_a_lead_has_been_made_an_event(
    factory: Factory, store: RawArtifactStore
) -> None:
    await discovery_world(factory, store)
    async with factory() as session:
        item = (
            await session.execute(
                NewsItem.__table__.select().where(NewsItem.source_id == "gdelt").limit(1)
            )
        ).first()
        assert item is not None
        session.add(
            MarketEvent(
                event_id=uuid.uuid4(),
                event_type="EARNINGS",
                first_public_observed_at=T0,
                confidence="REPORTED",
                primary_source_news_id=item.news_id,
            )
        )
        await session.commit()
    gate = (await doctor(factory, store))["GDELT discovery"]
    assert gate.state is State.FAIL
    assert "event(s) made from an item found by discovery" in gate.detail


async def test_the_discovery_gate_fails_with_too_many_active_ai_queries(
    factory: Factory, store: RawArtifactStore
) -> None:
    await discovery_world(factory, store)
    for n in range(10):
        await sql(
            factory,
            "INSERT INTO news_discovery_queries (query_id, query_class, query_text, timespan,"
            " max_records, interval_minutes, origin) VALUES (gen_random_uuid(), 'AI_RESEARCH',"
            " :text, '1h', 10, 60, 'AI')",
            text=f"Another idea {n}",
        )
    gate = (await doctor(factory, store))["GDELT discovery"]
    assert gate.state is State.FAIL and "11 active AI research queries" in gate.detail


@pytest.mark.parametrize(
    ("target", "broken", "message"),
    [
        ("validate_terms", lambda terms: terms, "was accepted (it could ask for everything)"),
        (
            "parse_gdelt",
            lambda query_class: lambda body: SimpleNamespace(items=(), skipped=0),
            "was not read",
        ),
        (
            "parse_gdelt",
            lambda query_class: (
                lambda body: SimpleNamespace(
                    items=(SimpleNamespace(published_at="2026-10-19T11:30:00Z", flags=()),),
                    skipped=1,
                )
            ),
            "not flagged as a candidate",
        ),
        (
            "parse_gdelt",
            lambda query_class: (
                lambda body: SimpleNamespace(
                    items=(
                        SimpleNamespace(
                            published_at="2026-10-19T11:30:00Z",
                            flags=("DISCOVERY", "RESEARCH_CANDIDATE"),
                        ),
                    ),
                    skipped=0,
                )
            ),
            "hostile scheme was kept",
        ),
        (
            "parse_gdelt",
            lambda query_class: (
                lambda body: SimpleNamespace(
                    items=(
                        SimpleNamespace(
                            published_at="2026-10-19T11:30:00+00:00",
                            flags=("DISCOVERY", "RESEARCH_CANDIDATE"),
                        ),
                    ),
                    skipped=1,
                )
            ),
            "compact time was not read as UTC",
        ),
        (
            "plan_cycle",
            lambda queries, attempts, now, per_cycle=6: list(reversed(queries))[:per_cycle],
            "highest class first",
        ),
        (
            "plan_cycle",
            lambda queries, attempts, now, per_cycle=6: sorted(
                queries, key=lambda q: q.query_class != "AI_RESEARCH"
            )[:per_cycle],
            "research took a slot",
        ),
    ],
)
async def test_the_discovery_gate_fails_when_the_code_stops_keeping_its_rules(
    factory: Factory,
    store: RawArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    broken: object,
    message: str,
) -> None:
    from trading_platform.news import doctor as module

    monkeypatch.setattr(module, target, broken)
    gate = (await doctor(factory, store))["GDELT discovery"]
    assert gate.state is State.FAIL and message in gate.detail, gate


async def test_a_detector_that_merges_different_stories_fails_the_duplicate_gates(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import regression_corpus
    from trading_platform.news.duplicates import Clusters, PairScore, Verdict

    everything = PairScore(Verdict.DUPLICATE, 1.0, 0, ("merge it",), ())
    monkeypatch.setattr(regression_corpus, "score_pair", lambda a, b: everything)
    checks = await doctor(factory, store)
    assert checks["near-duplicate regression"].state is State.FAIL
    assert "FALSE MERGE" in checks["near-duplicate regression"].detail
    assert "labelled pairs" in checks["near-duplicate regression"].detail

    everything_grouped = lambda docs: Clusters(groups=[tuple(docs)])  # noqa: E731
    monkeypatch.setattr(regression_corpus, "cluster", everything_grouped)
    checks = await doctor(factory, store)
    assert checks["event clustering regression"].state is State.FAIL
    assert "labelled sets" in checks["event clustering regression"].detail
    assert exit_code(list(checks.values())) == 1


@pytest.mark.parametrize(
    ("target", "broken", "message"),
    [
        (
            "parse_feed",
            lambda body, **_: SimpleNamespace(items=(), skipped=0),
            "feed parsed to 0 items",
        ),
        (
            "cluster",
            lambda docs: SimpleNamespace(groups=[], possible=[], complete=True),
            "made 0 groups",
        ),
        (
            "cluster",
            lambda docs: SimpleNamespace(groups=[tuple(docs)], possible=[], complete=False),
            "template headlines made 1 groups",
        ),
        (
            "parse_feed",
            lambda body, **_: SimpleNamespace(
                items=tuple(SimpleNamespace(source_item_id="same") for _ in range(10_000)),
                skipped=0,
            ),
            "lost their identity",
        ),
        (
            "parse_feed",
            lambda body, **_: SimpleNamespace(
                items=tuple(SimpleNamespace(source_item_id=str(i)) for i in range(10_000)),
                skipped=3,
            ),
            "parsed to 10000 items",
        ),
        (
            "cluster",
            lambda docs: SimpleNamespace(
                groups=[tuple(docs[:9])] * 200, possible=[], complete=True
            ),
            "made 200 groups",
        ),
        (
            "cluster",
            lambda docs: SimpleNamespace(
                groups=[tuple(docs[:10])] * 200, possible=[1], complete=True
            ),
            "made 200 groups",
        ),
        (
            "parse_feed",
            lambda body, **_: 1 / 0,
            "ZeroDivisionError",
        ),
        (
            "cluster",
            lambda docs: SimpleNamespace(
                groups=[
                    tuple(d for d in docs if d.ref.split("-")[0] == story)
                    for story in sorted({d.ref.split("-")[0] for d in docs})
                ],
                possible=[],
                complete=False,
            ),
            "template headlines made 200 groups",
        ),
    ],
)
async def test_the_load_gate_fails_when_volume_is_handled_wrongly(
    factory: Factory,
    store: RawArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    broken: object,
    message: str,
) -> None:
    from trading_platform.news import doctor as module

    monkeypatch.setattr(module, target, broken)
    checks = await doctor(factory, store)
    assert checks["load/soak"].state is State.FAIL, checks["load/soak"]
    assert message in checks["load/soak"].detail


async def test_a_gate_that_crashes_is_a_failed_gate_and_the_others_still_report(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import doctor as module

    def check_taxonomy() -> Check:
        raise RuntimeError("boom")

    async def check_dedupe(ctx: Context) -> Check:
        raise RuntimeError("bang")

    monkeypatch.setattr(module, "check_taxonomy", check_taxonomy)
    monkeypatch.setattr(module, "check_dedupe", check_dedupe)
    checks = await doctor(factory, store)
    assert checks["taxonomy"].state is State.FAIL
    assert "the check itself failed: RuntimeError: boom" in checks["taxonomy"].detail
    assert checks["dedupe"].state is State.FAIL
    assert "bang" in checks["dedupe"].detail
    assert checks["REST API"].state is State.PASS  # the rest still ran
    assert checks["load/soak"].state is State.PASS
    assert exit_code(list(checks.values())) == 1


@pytest.mark.parametrize("flaw", ["drops", "repeats", "reorders"])
async def test_the_load_gate_fails_when_the_hub_loses_or_repeats_messages(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch, flaw: str
) -> None:
    from trading_platform.api.user_events import UserEventHub
    from trading_platform.news import doctor as module

    class Flawed(UserEventHub):
        sent = 0
        held = None

        def publish_all(self, envelope):  # type: ignore[no-untyped-def]
            if uuid.UUID(envelope.payload["event_id"]).int > 1000:
                return super().publish_all(envelope)  # not the load gate's: leave it be
            Flawed.sent += 1
            if flaw == "drops" and Flawed.sent % 7 == 0:
                return 0
            if flaw == "reorders" and Flawed.sent == 1:
                Flawed.held = envelope  # the first is delivered after the second
                return 0
            if flaw == "reorders" and Flawed.sent == 2:
                count = super().publish_all(envelope)
                super().publish_all(Flawed.held)
                return count
            count = super().publish_all(envelope)
            if flaw == "repeats":
                super().publish_all(envelope)
            return count

    monkeypatch.setattr(module, "UserEventHub", Flawed)
    checks = await doctor(factory, store)
    assert checks["load/soak"].state is State.FAIL
    assert "once and in order" in checks["load/soak"].detail


async def test_the_load_gate_fails_when_a_burst_does_not_fit_a_sockets_queue(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.api import user_events

    monkeypatch.setattr(user_events, "MAX_QUEUED_EVENTS", 50)  # a 100-event burst now overflows
    checks = await doctor(factory, store)
    assert checks["load/soak"].state is State.FAIL
    assert "once and in order" in checks["load/soak"].detail
    assert "AttributeError" not in checks["load/soak"].detail  # a resync is handled, not a crash


async def test_the_load_gate_warns_when_a_step_is_very_slow(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import doctor as module

    monkeypatch.setattr(module, "LOAD_SLOW_SECONDS", -1.0)
    checks = await doctor(factory, store)
    assert checks["load/soak"].state is State.WARN
    assert "parse took" in checks["load/soak"].detail


async def test_the_load_gate_fails_when_a_socket_is_not_told_to_resync(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.api import user_events
    from trading_platform.news import doctor as module

    monkeypatch.setattr(user_events, "MAX_QUEUED_EVENTS", 10_000)
    monkeypatch.setattr(module, "MAX_QUEUED_EVENTS", 10_000)
    checks = await doctor(factory, store)
    assert checks["load/soak"].state is State.FAIL
    assert (
        "never read" in checks["load/soak"].detail
        or "once and in order" in checks["load/soak"].detail
    )


async def test_a_wrong_time_zone_handling_in_the_stored_data_fails_the_gate(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    await sql(
        factory,
        "UPDATE news_items SET published_at_confidence = 'UNKNOWN_ZONE'"
        " WHERE source_id = 'fed_press'",
    )
    checks = await doctor(factory, store)
    assert checks["timestamp normalization"].state is State.FAIL
    assert "UTC time and confidence disagree" in checks["timestamp normalization"].detail


async def test_a_moved_first_sight_or_a_gap_in_the_history_fails_the_gates(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    await sql(
        factory,
        "UPDATE news_revisions SET observed_at = observed_at + interval '1 hour'"
        " WHERE revision_number = 1 AND news_id IN"
        " (SELECT news_id FROM news_items WHERE source_id = 'fed_press')",
    )
    checks = await doctor(factory, store)
    assert checks["first-observed semantics"].state is State.FAIL
    assert "first sight is not their first version" in checks["first-observed semantics"].detail

    await sql(
        factory,
        "UPDATE news_revisions SET observed_at = observed_at - interval '1 hour'"
        " WHERE revision_number = 1 AND news_id IN"
        " (SELECT news_id FROM news_items WHERE source_id = 'fed_press')",
    )
    await sql(
        factory, "DELETE FROM news_revisions WHERE revision_number = 2 AND basis = 'PUBLISHER_FEED'"
    )
    checks = await doctor(factory, store)
    assert checks["revision chains"].state is State.FAIL
    assert "not exactly 1..current" in checks["revision chains"].detail


async def test_text_that_differs_from_its_latest_version_fails_the_chain_gate(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    await sql(
        factory, "UPDATE news_items SET title = 'edited in place' WHERE source_id = 'fed_press'"
    )
    checks = await doctor(factory, store)
    assert checks["revision chains"].state is State.FAIL
    assert "differs from their latest version" in checks["revision chains"].detail


async def test_a_stored_url_that_is_not_canonical_fails_the_url_gate(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    await sql(
        factory,
        "UPDATE news_items SET canonical_url = 'HTTP://Fed.Example.gov:80/a?utm_source=x'"
        " WHERE source_id = 'fed_press'",
    )
    checks = await doctor(factory, store)
    assert checks["URL normalization"].state is State.FAIL
    assert "change when canonicalized" in checks["URL normalization"].detail


async def test_stored_bytes_that_changed_or_vanished_fail_the_observation_gate(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await healthy_world(factory, store)
    kept = await _kept_payload_paths(factory)
    assert kept  # fed_press keeps payloads (a reviewed STORE_PAYLOAD source)
    checks = await doctor(factory, store)
    assert checks["immutable observations"].state is State.PASS
    assert "re-hashed" in checks["immutable observations"].detail

    target = tmp_path / "raw" / kept[0]
    target.write_bytes(b"tampered")
    checks = await doctor(factory, store)
    assert checks["immutable observations"].state is State.FAIL
    assert "no longer matches its hash" in checks["immutable observations"].detail

    target.unlink()
    checks = await doctor(factory, store)
    assert checks["immutable observations"].state is State.FAIL
    assert "file missing" in checks["immutable observations"].detail


async def _kept_payload_paths(factory: Factory) -> list[str]:
    async with factory() as session:
        rows = await session.execute(
            text("SELECT payload_ref FROM raw_news_observations WHERE payload_ref IS NOT NULL")
        )
        return [r[0] for r in rows]


async def test_two_items_of_one_source_at_one_address_are_a_warning_not_a_merge(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    async with factory() as session:
        for item_id in ("g-1", "g-2"):
            await observe_item(
                session,
                store,
                "ecb_press",
                IncomingItem(
                    title=f"Live blog {item_id}",
                    source_item_id=item_id,
                    url="https://ecb.example.eu/live",
                ),
                Fetch("https://ecb.example.eu/press.xml", T0, 200, b"<x/>"),
            )
        await session.commit()
    checks = await doctor(factory, store)
    assert checks["exact dedupe"].state is State.WARN
    assert "shared by several items" in checks["exact dedupe"].detail


async def test_filings_that_were_never_bridged_are_a_warning_with_the_command(
    factory: Factory, store: RawArtifactStore
) -> None:
    await load_world(factory, store)  # filings, but the bridge never ran
    checks = await doctor(factory, store)
    assert checks["SEC filings bridge"].state is State.WARN
    assert "news filings" in checks["SEC filings bridge"].detail


async def test_an_event_known_before_its_item_or_with_a_foreign_primary_item_fails(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    event_id = event_id_for(ACC_Q2)
    await sql(
        factory,
        "UPDATE market_events SET first_public_observed_at ="
        " first_public_observed_at - interval '1 day' WHERE event_id = :e",
        e=event_id,
    )
    checks = await doctor(factory, store)
    assert checks["events and their items"].state is State.FAIL
    assert "known before any item" in checks["events and their items"].detail

    await sql(
        factory,
        "UPDATE market_events SET first_public_observed_at ="
        " first_public_observed_at + interval '1 day' WHERE event_id = :e",
        e=event_id,
    )
    other = await _one(factory, "SELECT news_id FROM news_items WHERE source_id = 'fed_press'")
    await sql(
        factory,
        "UPDATE market_events SET primary_source_news_id = :n WHERE event_id = :e",
        n=other,
        e=event_id,
    )
    checks = await doctor(factory, store)
    assert checks["events and their items"].state is State.FAIL
    assert "primary item is not one of their items" in checks["events and their items"].detail


async def _one(factory: Factory, statement: str) -> uuid.UUID:
    async with factory() as session:
        return (await session.execute(text(statement))).scalar_one()


async def test_a_link_claiming_a_cik_the_company_lacks_fails_and_a_stale_registry_warns(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    await sql(
        factory,
        "UPDATE event_entity_links SET matched_value = 'CIK 0000000001'"
        " WHERE method = 'EXPLICIT_SOURCE_ID' AND event_id = :e",
        e=event_id_for(ACC_Q2),
    )
    checks = await doctor(factory, store)
    assert checks["entity resolution"].state is State.FAIL
    assert "claiming a CIK" in checks["entity resolution"].detail

    await sql(
        factory,
        "UPDATE event_entity_links SET matched_value = 'CIK 0000320193'"
        " WHERE method = 'EXPLICIT_SOURCE_ID' AND event_id = :e",
        e=event_id_for(ACC_Q2),
    )
    # the registry later says the instrument stopped being the issuer's before these filings
    await sql(factory, "UPDATE issuer_instrument_links SET valid_to = '2026-01-31'")
    checks = await doctor(factory, store)
    assert checks["entity resolution"].state is State.WARN
    assert "no longer explains" in checks["entity resolution"].detail


async def test_an_event_whose_type_cannot_be_traced_is_a_warning(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    checks = await doctor(factory, store)
    assert checks["event types"].state is State.PASS
    assert "REGULATORY_FILING" in checks["event types"].detail
    await sql(
        factory,
        "UPDATE market_events SET classification_rule = NULL WHERE event_id = :e",
        e=event_id_for(ACC_Q2),
    )
    checks = await doctor(factory, store)
    assert checks["event types"].state is State.WARN
    assert "cannot be traced" in checks["event types"].detail


async def test_the_replay_gate_walks_the_stream_and_fails_when_it_is_out_of_order(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.news import doctor as module
    from trading_platform.news.replay import Entry, Kind
    from trading_platform.news.replay import replay as real_replay

    await healthy_world(factory, store)
    checks = await doctor(factory, store)
    assert checks["replay"].state is State.PASS
    assert "entries in order" in checks["replay"].detail

    async def disordered(session, **kwargs):  # type: ignore[no-untyped-def]
        entries = await real_replay(session, **kwargs)
        return list(reversed(entries))  # the newest first: a broken stream

    monkeypatch.setattr(module, "replay", disordered)
    checks = await doctor(factory, store)
    assert checks["replay"].state is State.FAIL
    assert "not after the entry before it" in checks["replay"].detail

    async def update_first(session, **kwargs):  # type: ignore[no-untyped-def]
        entries = await real_replay(session, **kwargs)
        stray = Entry(Kind.EVENT_UPDATED, entries[0].at, "x", uuid.uuid4(), {})
        return [stray, *entries]  # a change to an event nobody has been told of

    monkeypatch.setattr(module, "replay", update_first)
    checks = await doctor(factory, store)
    assert checks["replay"].state is State.FAIL
    assert "before its event is known" in checks["replay"].detail


async def test_a_recorded_change_without_a_note_or_that_edited_the_text_fails(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    await sql(factory, "UPDATE news_revisions SET note = NULL WHERE basis = 'OPERATOR'")
    checks = await doctor(factory, store)
    assert checks["corrections/retractions"].state is State.FAIL
    assert "no note or not recorded by a person" in checks["corrections/retractions"].detail

    await sql(factory, "UPDATE news_revisions SET note = 'why' WHERE basis = 'OPERATOR'")
    await sql(factory, "UPDATE news_revisions SET title = 'rewritten' WHERE basis = 'OPERATOR'")
    checks = await doctor(factory, store)
    assert checks["corrections/retractions"].state is State.FAIL
    assert "changed the text they retract" in checks["corrections/retractions"].detail


async def test_registry_drift_a_missing_config_and_a_missing_family_are_reported(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    await sql(
        factory,
        "UPDATE news_sources SET copyright_policy = 'METADATA_ONLY' WHERE source_id = 'fed_press'",
    )
    checks = await doctor(factory, store)
    assert checks["source registry"].state is State.WARN
    assert "differs from the file for fed_press" in checks["source registry"].detail

    unreadable = await doctor(factory, store, config=None, error="no such file")
    assert unreadable["source registry"].state is State.FAIL
    assert "no such file" in unreadable["source registry"].detail
    assert unreadable["Fed adapter"].state is State.SKIPPED

    without_ecb = NewsConfig.model_validate(
        {
            "version": 1,
            "user_agent": "agici-research/0.1 (test)",
            "sources": [s for s in CONFIG.model_dump()["sources"] if s["source_id"] != "ecb_press"],
        }
    )
    partial = await doctor(factory, store, config=without_ecb)
    assert partial["ECB adapter"].state is State.FAIL


async def test_a_source_the_world_refuses_is_a_warning_in_health_and_the_adapter(
    factory: Factory, store: RawArtifactStore
) -> None:
    await healthy_world(factory, store)
    async with factory() as session:
        for source in ("fed_press",):
            await session.execute(
                text(
                    "INSERT INTO source_cursors (source_id, feed_url, last_attempt_at,"
                    " last_success_at, consecutive_failures, last_http_status, circuit_open_until)"
                    " VALUES (:s, :u, :t, NULL, 3, 403, :c)"
                ),
                {
                    "s": source,
                    "u": "https://fed.example.gov/press.xml",
                    "t": SOON - timedelta(minutes=1),
                    "c": SOON + timedelta(hours=6),
                },
            )
            await session.execute(
                text(
                    "INSERT INTO news_ingestion_runs (run_id, source_id, feed_url, started_at,"
                    " outcome, http_status) VALUES (:r, :s, :u, :t, 'FETCH_FAILED', 403)"
                ),
                {
                    "r": uuid.uuid4(),
                    "s": source,
                    "u": "https://fed.example.gov/press.xml",
                    "t": SOON - timedelta(minutes=1),
                },
            )
        await session.commit()
    checks = await doctor(factory, store)
    assert checks["Fed adapter"].state is State.WARN
    assert checks["source health"].state is State.WARN
    assert "AUTH_ERROR" in checks["source health"].detail


async def test_the_command_prints_one_line_per_gate_and_exits_1_on_a_failure(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await healthy_world(factory, store)
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(
            work(factory, tmp_path / "raw"), loop
        ).result(),
    )
    config_path = tmp_path / "news_sources.yaml"
    config_path.write_text(yaml.safe_dump(CONFIG.model_dump(mode="json")), encoding="utf-8")

    async def run(*argv: str) -> tuple[int, str]:
        args = root_cli.build_parser().parse_args(["news", "--config", str(config_path), *argv])
        code = await asyncio.to_thread(args.func, args)
        return code, capsys.readouterr().out

    code, out = await run("doctor")
    assert code == 0 and out.startswith("M9 doctor")
    assert "[PASS] taxonomy: 27 types" in out and "[PASS] replay:" in out
    assert "[PASS] WebSocket" in out and "[WARN] latency telemetry" in out
    assert "[SKIPPED] news UI" in out

    await sql(
        factory, "UPDATE news_items SET title = 'edited in place' WHERE source_id = 'fed_press'"
    )
    code, out = await run("--json", "doctor")
    report = json.loads(out)
    assert code == 1 and report["failed"] == ["revision chains"]
    assert {c["state"] for c in report["checks"]} >= {
        "PASS",
        "WARN",
        "FAIL",
        "NOT BUILT",
        "SKIPPED",
    }


async def test_the_websocket_gate_passes_on_fixtures_and_says_what_it_did_not_exercise(
    factory: Factory, store: RawArtifactStore
) -> None:
    check = (await doctor(factory, store))["WebSocket"]
    assert check.state is State.PASS, check.detail
    assert "market_event.created" not in check.detail  # a verdict, not a dump
    assert "integration tests, not by this command" in check.detail


async def test_the_websocket_gate_fails_a_hub_that_misdelivers(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.api.user_events import UserEventHub
    from trading_platform.news import doctor as doctor_module

    class Careless(UserEventHub):
        def publish_all(self, envelope):  # type: ignore[no-untyped-def]
            return 1  # only one of two sockets was addressed

        def publish(self, user_id, envelope):  # type: ignore[no-untyped-def]
            return 2  # reached more than the user's own socket

    monkeypatch.setattr(doctor_module, "UserEventHub", Careless)
    check = (await doctor(factory, store))["WebSocket"]
    assert check.state is State.FAIL
    assert "not offered to every open socket" in check.detail
    assert "reached another's socket" in check.detail


async def test_the_websocket_gate_fails_a_socket_that_is_never_told_to_resync(
    factory: Factory, store: RawArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.api.user_events import UserEventHub, UserSubscription
    from trading_platform.news import doctor as doctor_module

    class Unbounded(UserSubscription):
        def offer(self, envelope):  # type: ignore[no-untyped-def]
            self._queue.append(envelope)  # no bound: never overflows
            self._wake.set()

    class Hub(UserEventHub):
        def subscribe(self, user_id):  # type: ignore[no-untyped-def]
            subscription = Unbounded(self, user_id)
            self._subscriptions.setdefault(user_id, set()).add(subscription)
            return subscription

    monkeypatch.setattr(doctor_module, "UserEventHub", Hub)
    check = (await doctor(factory, store))["WebSocket"]
    assert check.state is State.FAIL and "told to resync" in check.detail
