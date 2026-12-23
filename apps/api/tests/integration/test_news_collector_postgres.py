"""Polling feeds on real PostgreSQL, against a scripted HTTP server (M9.37, M9.38).

The server is an ``httpx.MockTransport``: nothing here touches the network. What is under test is
how the collector behaves when a feed is fine, unchanged, changed, slow to answer, rate limited,
refusing, or garbage: how it retries, when it stops, what it records, and that one failing source
cannot hurt itself by hammering or hurt another.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.core.clock import FrozenClock
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.data_sources.metrics import DEFAULT_METRICS
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.collector import (
    FeedSpec,
    PollOutcome,
    PollPolicy,
    poll_feed,
)
from trading_platform.news.ingestion import UnknownSourceError
from trading_platform.news.models import (
    NewsIngestionRun,
    NewsItem,
    NewsRevision,
    NewsSource,
    RawNewsObservation,
    SourceCursor,
)

T0 = datetime(2026, 9, 18, 12, 0, tzinfo=UTC)
URL = "https://feeds.example.org/press.xml"
SPEC = FeedSpec("fed", URL)


def feed(*titles: str, guid_prefix: str = "g") -> bytes:
    items = "".join(
        f"<item><title>{t}</title><guid>{guid_prefix}{i}</guid>"
        f"<link>https://feeds.example.org/p/{i}</link>"
        f"<pubDate>Fri, 18 Sep 2026 11:00:00 GMT</pubDate></item>"
        for i, t in enumerate(titles)
    )
    return f"<rss><channel><title>Press</title>{items}</channel></rss>".encode()


class Server:
    """Scripted responses, one per request; the last one repeats. Records what it was asked."""

    def __init__(self, *script: httpx.Response | Exception) -> None:
        self.script = list(script)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, Exception):
            raise step
        return step


def ok(body: bytes, etag: str | None = '"v1"') -> httpx.Response:
    headers = {"Content-Type": "application/xml"}
    if etag:
        headers["ETag"] = etag
    return httpx.Response(200, content=body, headers=headers)


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


@pytest.fixture
async def source(factory: Factory) -> None:
    async with factory() as session:
        session.add(
            NewsSource(
                source_id="fed",
                display_name="Federal Reserve",
                authority_class="PRIMARY_CENTRAL_BANK",
            )
        )
        await session.commit()


class Harness:
    def __init__(self, factory: Factory, store: RawArtifactStore) -> None:
        self.factory = factory
        self.store = store
        self.clock = FrozenClock(T0)
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    async def poll(self, server: Server, policy: PollPolicy | None = None):  # type: ignore[no-untyped-def]
        fetcher = HttpDirectoryFetcher(
            allowed_hosts={"feeds.example.org"},
            user_agent="test-agent",
            transport=httpx.MockTransport(server),
        )
        async with fetcher:
            return await poll_feed(
                self.factory,
                self.store,
                fetcher,
                SPEC,
                clock=self.clock,
                sleep=self.sleep,
                policy=policy,
                jitter=lambda: 0.0,
            )

    async def count(self, model: type) -> int:
        async with self.factory() as session:
            return (await session.execute(select(func.count()).select_from(model))).scalar_one()

    async def cursor(self) -> SourceCursor:
        async with self.factory() as session:
            return (await session.execute(select(SourceCursor))).scalar_one()

    async def runs(self) -> list[NewsIngestionRun]:
        async with self.factory() as session:
            return list(
                (
                    await session.execute(
                        select(NewsIngestionRun).order_by(NewsIngestionRun.started_at)
                    )
                ).scalars()
            )


@pytest.fixture
def harness(factory: Factory, store: RawArtifactStore, source: None) -> Harness:
    return Harness(factory, store)


# -- a good feed ----------------------------------------------------------------------------------
async def test_a_feed_is_read_recorded_and_its_validators_kept(harness: Harness) -> None:
    server = Server(ok(feed("FOMC statement", "Speech by Governor X")))
    result = await harness.poll(server)
    assert result.outcome is PollOutcome.OK
    assert (result.items_seen, result.items_new, result.items_revised) == (2, 2, 0)
    assert harness.clock.now() == T0
    cursor = await harness.cursor()
    assert cursor.etag == '"v1"' and cursor.last_success_at == T0 and cursor.last_new_item_at == T0
    assert cursor.consecutive_failures == 0 and cursor.circuit_open_until is None
    [run] = await harness.runs()
    assert (run.outcome, run.http_status, run.items_new, run.items_seen) == ("OK", 200, 2, 2)
    assert run.payload_sha256 and run.error is None
    assert await harness.count(NewsItem) == 2
    assert server.requests[0].headers["user-agent"] == "test-agent"
    assert "if-none-match" not in server.requests[0].headers  # nothing to validate yet


async def test_a_poll_is_recorded_in_the_provider_metrics(harness: Harness) -> None:
    DEFAULT_METRICS.reset()
    try:
        await harness.poll(Server(ok(feed("FOMC statement", "Speech by Governor X"))))
        harness.clock.advance(timedelta(minutes=5))
        await harness.poll(Server(ok(feed("FOMC statement", "Speech by Governor X"), etag=None)))
        assert (
            DEFAULT_METRICS.get("data_provider_requests_total", provider="fed", status="200") == 2
        )
        assert (
            DEFAULT_METRICS.get("data_ingest_records_total", provider="fed", data_type="news_item")
            == 2
        )
        assert (
            DEFAULT_METRICS.get(
                "data_duplicate_records_total", provider="fed", data_type="news_item"
            )
            == 2
        )
        assert (
            DEFAULT_METRICS.get("data_provider_last_success_timestamp", provider="fed") is not None
        )
        # the first poll found two new items, the second only known ones: 5 minutes since a new one
        assert (
            DEFAULT_METRICS.get(
                "data_provider_freshness_seconds", provider="fed", data_type="news_item"
            )
            == 300.0
        )
    finally:
        DEFAULT_METRICS.reset()


async def test_the_next_poll_asks_conditionally_and_a_304_is_a_cheap_success(
    harness: Harness,
) -> None:
    await harness.poll(Server(ok(feed("FOMC statement"), etag='"v1"')))
    harness.clock.advance(timedelta(minutes=5))
    server = Server(httpx.Response(304))
    result = await harness.poll(server)
    assert result.outcome is PollOutcome.NOT_MODIFIED and result.http_status == 304
    assert server.requests[0].headers["if-none-match"] == '"v1"'
    cursor = await harness.cursor()
    assert cursor.last_success_at == T0 + timedelta(minutes=5)
    assert cursor.last_new_item_at == T0  # nothing new happened
    assert await harness.count(NewsItem) == 1 and await harness.count(NewsIngestionRun) == 2


async def test_an_unchanged_feed_costs_no_new_observation_rows(harness: Harness) -> None:
    body = feed("FOMC statement", "Speech by Governor X")
    await harness.poll(Server(ok(body, etag=None)))
    before = await harness.count(RawNewsObservation)
    harness.clock.advance(timedelta(minutes=5))
    result = await harness.poll(Server(ok(body, etag=None)))  # a server that never says 304
    assert (result.items_seen, result.items_new, result.items_revised) == (2, 0, 0)
    assert await harness.count(RawNewsObservation) == before  # a quiet poll writes no evidence rows
    async with harness.factory() as session:
        items = (await session.execute(select(NewsItem))).scalars().all()
    assert {i.last_observed_at for i in items} == {T0 + timedelta(minutes=5)}  # but they were seen
    assert {i.first_observed_at for i in items} == {T0}


async def test_a_changed_headline_in_the_feed_becomes_a_revision(harness: Harness) -> None:
    await harness.poll(Server(ok(feed("Fed holds rates"))))
    harness.clock.advance(timedelta(minutes=10))
    result = await harness.poll(Server(ok(feed("Fed holds rates, 9-2"), etag='"v2"')))
    assert (result.items_new, result.items_revised) == (0, 1)
    assert await harness.count(NewsRevision) == 2
    cursor = await harness.cursor()
    assert cursor.last_new_item_at == T0 + timedelta(minutes=10)  # a revision counts as news


# -- retries and backoff --------------------------------------------------------------------------
async def test_transient_failures_are_retried_with_backoff_then_succeed(harness: Harness) -> None:
    server = Server(
        httpx.Response(503),
        httpx.ConnectError("boom"),  # a dropped connection is transient too
        ok(feed("FOMC statement")),
    )
    result = await harness.poll(server)
    assert result.outcome is PollOutcome.OK and result.attempts == 3
    assert len(server.requests) == 3
    assert harness.sleeps == [1.0, 2.0]  # exponential, jitter pinned to zero here
    cursor = await harness.cursor()
    assert cursor.consecutive_failures == 0


async def test_a_refusal_is_not_retried_and_pauses_the_feed_for_hours(harness: Harness) -> None:
    server = Server(httpx.Response(403))
    result = await harness.poll(server)
    assert result.outcome is PollOutcome.FETCH_FAILED and result.http_status == 403
    assert len(server.requests) == 1 and harness.sleeps == []  # no hammering after a 403
    assert result.circuit_open_until == T0 + timedelta(hours=6)
    [run] = await harness.runs()
    assert run.outcome == "FETCH_FAILED" and run.http_status == 403 and "403" in (run.error or "")


async def test_rate_limiting_honours_retry_after_and_pauses_for_as_long_as_asked(
    harness: Harness,
) -> None:
    server = Server(httpx.Response(429, headers={"Retry-After": "120"}))
    result = await harness.poll(server)
    assert result.outcome is PollOutcome.FETCH_FAILED and result.http_status == 429
    assert harness.sleeps and min(harness.sleeps) >= 120  # waited at least what the server said
    assert result.circuit_open_until == T0 + timedelta(seconds=120)


async def test_an_enormous_retry_after_is_capped(harness: Harness) -> None:
    result = await harness.poll(Server(httpx.Response(429, headers={"Retry-After": "999999"})))
    assert result.circuit_open_until == T0 + timedelta(hours=1)


# -- the circuit breaker --------------------------------------------------------------------------
async def test_repeated_failures_open_the_circuit_and_it_makes_no_requests_while_open(
    harness: Harness,
) -> None:
    policy = PollPolicy(max_attempts=1, failure_threshold=3, base_cooldown=timedelta(minutes=5))
    server = Server(httpx.Response(500))
    for expected_failures in (1, 2):
        result = await harness.poll(server, policy)
        assert result.outcome is PollOutcome.FETCH_FAILED and result.circuit_open_until is None
        assert (await harness.cursor()).consecutive_failures == expected_failures
        harness.clock.advance(timedelta(minutes=1))
    third = await harness.poll(server, policy)  # the threshold: the breaker opens
    assert third.circuit_open_until == harness.clock.now() + timedelta(minutes=5)
    sent = len(server.requests)

    harness.clock.advance(timedelta(minutes=2))
    paused = await harness.poll(server, policy)
    assert paused.outcome is PollOutcome.CIRCUIT_OPEN and len(server.requests) == sent  # no request
    assert (await harness.runs())[-1].outcome == "CIRCUIT_OPEN"
    assert (await harness.cursor()).consecutive_failures == 3  # waiting is not another failure

    harness.clock.advance(timedelta(minutes=10))  # past the cooldown: one attempt is allowed
    healed = await harness.poll(Server(ok(feed("FOMC statement"))), policy)
    assert healed.outcome is PollOutcome.OK
    cursor = await harness.cursor()
    assert cursor.consecutive_failures == 0 and cursor.circuit_open_until is None


async def test_the_cooldown_grows_with_each_further_failure_up_to_a_cap(harness: Harness) -> None:
    policy = PollPolicy(
        max_attempts=1,
        failure_threshold=1,
        base_cooldown=timedelta(minutes=5),
        max_cooldown=timedelta(minutes=30),
    )
    server = Server(httpx.Response(500))
    cooldowns = []
    for _ in range(5):
        result = await harness.poll(server, policy)
        assert result.circuit_open_until is not None
        cooldowns.append(result.circuit_open_until - harness.clock.now())
        harness.clock.advance(timedelta(hours=1))  # always past the cooldown, so it really polls
    assert cooldowns == [
        timedelta(minutes=5),
        timedelta(minutes=10),
        timedelta(minutes=20),
        timedelta(minutes=30),
        timedelta(minutes=30),  # capped
    ]


async def test_the_circuit_belongs_to_one_feed_and_survives_a_restart(
    harness: Harness, factory: Factory, store: RawArtifactStore
) -> None:
    policy = PollPolicy(max_attempts=1, failure_threshold=1)
    await harness.poll(Server(httpx.Response(500)), policy)
    # a brand-new collector process (new harness, same database) still finds the breaker open
    restarted = Harness(factory, store)
    restarted.clock = FrozenClock(T0 + timedelta(minutes=1))
    server = Server(ok(feed("x")))
    result = await restarted.poll(server, policy)
    assert result.outcome is PollOutcome.CIRCUIT_OPEN and server.requests == []


# -- what is not a feed ----------------------------------------------------------------------------
async def test_a_block_page_is_a_parse_failure_kept_as_a_hash_and_does_not_move_the_validators(
    harness: Harness,
) -> None:
    await harness.poll(Server(ok(feed("FOMC statement"), etag='"good"')))
    harness.clock.advance(timedelta(minutes=5))
    page = b"<!DOCTYPE html><html><body>Access denied</body></html>"
    result = await harness.poll(Server(ok(page, etag='"blocked"')))
    assert result.outcome is PollOutcome.PARSE_FAILED and "web page" in (result.error or "")
    cursor = await harness.cursor()
    assert cursor.etag == '"good"'  # the next poll refetches instead of trusting the bad answer
    assert cursor.consecutive_failures == 1 and cursor.last_error
    failed = (await harness.runs())[-1]
    assert failed.outcome == "PARSE_FAILED" and failed.payload_sha256  # the dead-letter trail
    assert await harness.count(NewsItem) == 1  # the earlier good items are untouched


async def test_a_redirect_to_another_host_is_refused_and_counted(harness: Harness) -> None:
    server = Server(httpx.Response(302, headers={"Location": "https://evil.example.net/feed.xml"}))
    result = await harness.poll(server)
    assert result.outcome is PollOutcome.FETCH_FAILED and "not an allowed source host" in (
        result.error or ""
    )
    assert len(server.requests) == 1  # never followed, never retried


async def test_entries_without_a_title_are_counted_and_the_rest_are_kept(harness: Harness) -> None:
    body = (
        b"<rss><channel>"
        b"<item><guid>a</guid></item>"
        b"<item><title>Real one</title><guid>b</guid></item>"
        b"</channel></rss>"
    )
    result = await harness.poll(Server(ok(body)))
    assert (result.items_seen, result.items_new, result.items_skipped) == (1, 1, 1)
    [run] = await harness.runs()
    assert run.items_skipped == 1


async def test_an_unregistered_source_is_a_configuration_error(
    factory: Factory, store: RawArtifactStore
) -> None:
    harness = Harness(factory, store)  # no source registered
    with pytest.raises(UnknownSourceError):
        await harness.poll(Server(ok(feed("x"))))
    assert await harness.count(NewsIngestionRun) == 0


# -- running for weeks unattended -------------------------------------------------------------
async def test_a_night_offline_is_not_followed_by_hours_of_silence(harness: Harness) -> None:
    policy = PollPolicy(max_attempts=1)
    offline = Server(httpx.ConnectError("no network"))
    for _ in range(40):
        result = await harness.poll(offline, policy)
        harness.clock.advance(timedelta(minutes=30))
    assert result.circuit_open_until is not None
    assert result.circuit_open_until - (harness.clock.now() - timedelta(minutes=30)) <= timedelta(
        minutes=10
    )
    back = await harness.poll(Server(ok(feed("FOMC statement"))), policy)
    assert back.outcome is PollOutcome.OK


async def test_a_long_retry_after_does_not_hold_up_the_other_feeds(harness: Harness) -> None:
    server = Server(httpx.Response(429, headers={"Retry-After": "3000"}))
    result = await harness.poll(server)
    assert harness.sleeps == [] and len(server.requests) == 1
    assert result.circuit_open_until == T0 + timedelta(seconds=3000)


async def test_a_paused_feed_is_recorded_once_however_often_it_is_looked_at(
    harness: Harness,
) -> None:
    policy = PollPolicy(max_attempts=1, failure_threshold=1)
    for _ in range(4):
        await harness.poll(Server(httpx.Response(500)), policy)
        harness.clock.advance(timedelta(minutes=1))
    assert [r.outcome for r in await harness.runs()] == ["FETCH_FAILED", "CIRCUIT_OPEN"]


async def test_a_pause_written_by_a_wrong_clock_is_not_obeyed_for_a_year(harness: Harness) -> None:
    harness.clock.advance(timedelta(days=365))
    await harness.poll(Server(httpx.Response(403)))
    harness.clock.advance(timedelta(days=-365))
    assert (await harness.poll(Server(ok(feed("x"))))).outcome is PollOutcome.OK


async def test_a_feed_that_drips_forever_is_given_up(harness: Harness) -> None:
    async def drip() -> AsyncIterator[bytes]:
        while True:
            yield b" "
            await asyncio.sleep(0.01)

    server = Server(httpx.Response(200, content=drip()))
    policy = PollPolicy(max_attempts=1, request_timeout=timedelta(seconds=0.2))
    result = await asyncio.wait_for(harness.poll(server, policy), 20)
    assert result.outcome is PollOutcome.FETCH_FAILED and "too long" in (result.error or "")


async def test_one_item_the_database_cannot_hold_does_not_cost_the_feed(harness: Harness) -> None:
    noise = "".join(hashlib.sha256(str(i).encode()).hexdigest() for i in range(400))
    body = (
        "<rss><channel><title>t</title>"
        f"<item><title>bad</title><guid>{noise}</guid></item>"
        "<item><title>good</title><guid>g1</guid></item></channel></rss>"
    ).encode()
    result = await harness.poll(Server(ok(body)))
    assert result.outcome is PollOutcome.OK
    assert (result.items_new, result.items_skipped) == (1, 1)


async def test_an_unreadable_encoding_is_a_parse_failure(harness: Harness) -> None:
    for name in ("shift_jis", "nonsense"):
        body = f'<?xml version="1.0" encoding="{name}"?><rss><channel/></rss>'.encode()
        assert (await harness.poll(Server(ok(body)))).outcome is PollOutcome.PARSE_FAILED
