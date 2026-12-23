"""Polling one feed (M9.4, M9.37, M9.38): fetch it politely, read it, record what it said.

``poll_feed`` is one pass over one feed of one source. It never lets one failing source hurt another
or hurt itself by hammering:

* a conditional request (``ETag`` / ``Last-Modified``) so an unchanged feed costs a ``304``
* retries only for what can pass: a network failure, ``429`` and ``500/502/503/504``, with
  exponential backoff plus jitter, and the server's own ``Retry-After`` honoured. A refusal
  (``401``/``403``) is never retried
* a circuit breaker per feed, kept in the database so it survives a restart: after repeated failures
  polling pauses for a growing cooldown; a ``429`` pauses it for as long as the server asked; a
  refusal pauses it for hours. While open, a poll makes no request and says so
* every poll is recorded (``news_ingestion_runs``), including the failures: that record is the
  dead-letter trail, and a parse failure keeps the hash of the bytes that could not be read
* one bad item in a feed is skipped and counted, never allowed to cost the rest of the feed

The database is never held open across a network call: the circuit is read first, the request is
made with no transaction open, and the result is written afterwards.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.core.clock import Clock
from trading_platform.data_sources.directory_fetch import (
    FetchedBody,
    FetchError,
    HttpDirectoryFetcher,
    NotModified,
)
from trading_platform.data_sources.metrics import (
    DEFAULT_METRICS,
    DataMetrics,
    error_type_for_status,
)
from trading_platform.data_sources.retry import (
    AUTH_ERROR_STATUS_CODES,
    is_retryable_status,
    next_retry_delay,
)
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.domain.identity import payload_hash
from trading_platform.news.feeds import FeedParseError, ParsedFeed, parse_feed
from trading_platform.news.ingestion import (
    Fetch,
    InvalidItemError,
    Outcome,
    UnknownSourceError,
    observe_item,
)
from trading_platform.news.models import NewsIngestionRun, NewsSource, SourceCursor

_MAX_ERROR_CHARS = 500


class PollOutcome(StrEnum):
    OK = "OK"
    NOT_MODIFIED = "NOT_MODIFIED"
    FETCH_FAILED = "FETCH_FAILED"
    PARSE_FAILED = "PARSE_FAILED"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"


@dataclass(frozen=True)
class FeedSpec:
    source_id: str
    feed_url: str
    summary_chars: int = 1000
    # how to read the answer: the feed parser unless a source answers in another shape (discovery)
    parse: Callable[[bytes], ParsedFeed] | None = None
    content_type: str = "application/xml"


@dataclass(frozen=True)
class PollPolicy:
    max_attempts: int = 3
    failure_threshold: int = 5
    base_cooldown: timedelta = timedelta(minutes=5)
    max_cooldown: timedelta = timedelta(hours=6)
    refusal_cooldown: timedelta = timedelta(hours=6)
    max_retry_after: timedelta = timedelta(hours=1)
    # with no answer at all (offline, asleep, no DNS) the server asked for nothing: look again soon
    max_offline_cooldown: timedelta = timedelta(minutes=10)
    # a longer Retry-After is served by the circuit, not by holding up every other feed
    max_wait_in_poll: timedelta = timedelta(minutes=2)
    # one request in all, however slowly the bytes arrive
    request_timeout: timedelta = timedelta(minutes=2)

    @property
    def longest_pause(self) -> timedelta:
        return max(self.max_cooldown, self.refusal_cooldown, self.max_retry_after)


@dataclass(frozen=True)
class PollResult:
    outcome: PollOutcome
    http_status: int | None = None
    items_seen: int = 0
    items_new: int = 0
    items_revised: int = 0
    items_skipped: int = 0
    error: str | None = None
    circuit_open_until: datetime | None = None
    attempts: int = 0
    # seconds since this feed last produced a new or revised item, as of this poll (M0.47 freshness)
    since_new_item_seconds: float | None = None


Sleeper = Callable[[float], Awaitable[None]]


def _short(message: str) -> str:
    return message if len(message) <= _MAX_ERROR_CHARS else message[:_MAX_ERROR_CHARS] + "…"


async def _cursor(session: AsyncSession, spec: FeedSpec) -> SourceCursor:
    cursor = await session.get(SourceCursor, (spec.source_id, spec.feed_url))
    if cursor is None:
        cursor = SourceCursor(
            source_id=spec.source_id, feed_url=spec.feed_url, consecutive_failures=0
        )
        session.add(cursor)
        await session.flush()
    return cursor


def _run(
    spec: FeedSpec, started: datetime, finished: datetime, outcome: PollOutcome, **fields: object
) -> NewsIngestionRun:
    return NewsIngestionRun(
        run_id=uuid.uuid4(),
        source_id=spec.source_id,
        feed_url=spec.feed_url,
        started_at=started,
        finished_at=finished,
        outcome=outcome.value,
        latency_ms=int((finished - started).total_seconds() * 1000),
        **fields,
    )


def _cooldown_after(
    failures: int, error: FetchError | None, now: datetime, policy: PollPolicy
) -> datetime | None:
    """When the breaker opens, and until when. None: not yet."""

    if error is not None and error.status_code in AUTH_ERROR_STATUS_CODES:
        return now + policy.refusal_cooldown  # a refusal is not going to pass by waiting minutes
    if error is not None and error.retry_after is not None:
        return now + min(timedelta(seconds=error.retry_after), policy.max_retry_after)
    if failures < policy.failure_threshold:
        return None
    grown = policy.base_cooldown * (2 ** min(failures - policy.failure_threshold, 20))
    no_answer = error is not None and error.status_code is None
    cap = policy.max_offline_cooldown if no_answer else policy.max_cooldown
    return now + min(grown, cap)


async def _pause_is_recorded(session: AsyncSession, spec: FeedSpec, cursor: SourceCursor) -> bool:
    """One row per pause, not one per look: a watcher looks every minute."""

    query = select(NewsIngestionRun.run_id).where(
        NewsIngestionRun.source_id == spec.source_id,
        NewsIngestionRun.feed_url == spec.feed_url,
        NewsIngestionRun.outcome == PollOutcome.CIRCUIT_OPEN.value,
    )
    if cursor.last_attempt_at is not None:
        query = query.where(NewsIngestionRun.started_at >= cursor.last_attempt_at)
    return (await session.execute(query.limit(1))).first() is not None


async def poll_feed(
    factory: async_sessionmaker[AsyncSession],
    store: RawArtifactStore,
    fetcher: HttpDirectoryFetcher,
    spec: FeedSpec,
    *,
    clock: Clock,
    sleep: Sleeper = asyncio.sleep,
    policy: PollPolicy | None = None,
    jitter: Callable[[], float] | None = None,
    metrics: DataMetrics | None = None,
) -> PollResult:
    """One poll of one feed (see ``_poll_feed``), recorded into the M0.47 metrics."""

    started = clock.now()
    result = await _poll_feed(
        factory, store, fetcher, spec, clock=clock, sleep=sleep, policy=policy, jitter=jitter
    )
    latency_ms = (clock.now() - started).total_seconds() * 1000.0
    record_poll_metrics(
        metrics if metrics is not None else DEFAULT_METRICS, spec, result, latency_ms
    )
    return result


def record_poll_metrics(
    metrics: DataMetrics, spec: FeedSpec, result: PollResult, latency_ms: float
) -> None:
    """M0.47 for the news collector: the provider label is the news source id, never the URL."""

    provider = spec.source_id
    if result.outcome is PollOutcome.CIRCUIT_OPEN:
        return  # no request was made
    metrics.request(provider, result.http_status or "transport_error", latency_ms)
    if result.outcome in (PollOutcome.OK, PollOutcome.NOT_MODIFIED):
        metrics.success(provider)
    elif result.outcome is PollOutcome.PARSE_FAILED:
        metrics.error(provider, "invalid_response")
    elif result.http_status is not None:
        metrics.error(provider, error_type_for_status(result.http_status))
    else:
        metrics.error(provider, "network")
    if result.outcome is PollOutcome.OK:
        accepted = result.items_new + result.items_revised
        duplicates = result.items_seen - accepted - result.items_skipped
        if accepted:
            metrics.ingested(provider, "news_item", accepted)
        if duplicates > 0:
            metrics.duplicate(provider, "news_item", duplicates)
        if result.items_skipped:
            metrics.validation_failure(provider, "invalid_item", result.items_skipped)
        if result.since_new_item_seconds is not None:
            metrics.freshness(provider, "news_item", result.since_new_item_seconds)


async def _poll_feed(
    factory: async_sessionmaker[AsyncSession],
    store: RawArtifactStore,
    fetcher: HttpDirectoryFetcher,
    spec: FeedSpec,
    *,
    clock: Clock,
    sleep: Sleeper = asyncio.sleep,
    policy: PollPolicy | None = None,
    jitter: Callable[[], float] | None = None,
) -> PollResult:
    policy = policy or PollPolicy()
    started = clock.now()

    # 1. the circuit, and the validators for a conditional request
    async with factory() as session:
        source = await session.get(NewsSource, spec.source_id)
        if source is None or not source.enabled:
            raise UnknownSourceError(
                f"news source {spec.source_id!r} is not registered or is disabled"
            )
        cursor = await _cursor(session, spec)
        until = cursor.circuit_open_until
        # a pause longer than any we set was written while the computer's clock was wrong
        if until is not None and started < until <= started + policy.longest_pause:
            if not await _pause_is_recorded(session, spec, cursor):
                session.add(
                    _run(
                        spec,
                        started,
                        started,
                        PollOutcome.CIRCUIT_OPEN,
                        error="the circuit is open",
                    )
                )
            await session.commit()
            return PollResult(PollOutcome.CIRCUIT_OPEN, circuit_open_until=until)
        etag, last_modified = cursor.etag, cursor.last_modified
        await session.commit()

    # 2. the request, with no transaction open
    body: FetchedBody | NotModified | None = None
    failure: FetchError | None = None
    attempts = 0
    for attempt in range(policy.max_attempts):
        attempts += 1
        try:
            async with asyncio.timeout(policy.request_timeout.total_seconds()):
                body = await fetcher.fetch(
                    spec.feed_url, previous_etag=etag, previous_last_modified=last_modified
                )
            failure = None
            break
        except (FetchError, TimeoutError) as error:
            exc = (
                error
                if isinstance(error, FetchError)
                else FetchError("the request took too long", transient=True)
            )
            failure = exc
            retryable = exc.transient or (
                exc.status_code is not None and is_retryable_status(exc.status_code)
            )
            if not retryable or attempt + 1 >= policy.max_attempts:
                break
            wait = next_retry_delay(attempt + 1, jitter=jitter)
            if exc.retry_after is not None:
                if exc.retry_after > policy.max_wait_in_poll.total_seconds():
                    break
                wait = max(wait, exc.retry_after)
            await sleep(wait)

    now = clock.now()
    if failure is not None or body is None:
        return await _record_failure(
            factory, spec, started, now, policy, attempts, failure, PollOutcome.FETCH_FAILED
        )
    if isinstance(body, NotModified):
        async with factory() as session:
            cursor = await _cursor(session, spec)
            cursor.last_attempt_at = now
            cursor.last_success_at = now
            cursor.last_http_status = 304
            cursor.last_error = None
            cursor.consecutive_failures = 0
            cursor.circuit_open_until = None
            session.add(_run(spec, started, now, PollOutcome.NOT_MODIFIED, http_status=304))
            await session.commit()
        return PollResult(PollOutcome.NOT_MODIFIED, http_status=304, attempts=attempts)

    # 3. read it
    try:
        feed = (
            spec.parse(body.content)
            if spec.parse is not None
            else parse_feed(body.content, summary_chars=spec.summary_chars)
        )
    except FeedParseError as exc:
        return await _record_failure(
            factory,
            spec,
            started,
            now,
            policy,
            attempts,
            None,
            PollOutcome.PARSE_FAILED,
            message=str(exc),
            digest=payload_hash(body.content),
        )

    # 4. record what it said
    return await _record_feed(factory, store, spec, started, clock, attempts, feed, body)


async def _record_failure(
    factory: async_sessionmaker[AsyncSession],
    spec: FeedSpec,
    started: datetime,
    now: datetime,
    policy: PollPolicy,
    attempts: int,
    failure: FetchError | None,
    outcome: PollOutcome,
    *,
    message: str | None = None,
    digest: str | None = None,
) -> PollResult:
    text = _short(message or (str(failure) if failure else "the fetch failed"))
    async with factory() as session:
        cursor = await _cursor(session, spec)
        cursor.last_attempt_at = now
        cursor.last_error = text
        cursor.last_http_status = failure.status_code if failure else None
        cursor.consecutive_failures += 1
        cursor.circuit_open_until = _cooldown_after(
            cursor.consecutive_failures, failure, now, policy
        )
        until = cursor.circuit_open_until
        session.add(
            _run(
                spec,
                started,
                now,
                outcome,
                http_status=failure.status_code if failure else None,
                error=text,
                payload_sha256=digest,
            )
        )
        await session.commit()
    return PollResult(
        outcome,
        http_status=failure.status_code if failure else None,
        error=text,
        circuit_open_until=until,
        attempts=attempts,
    )


async def _record_feed(
    factory: async_sessionmaker[AsyncSession],
    store: RawArtifactStore,
    spec: FeedSpec,
    started: datetime,
    clock: Clock,
    attempts: int,
    feed: ParsedFeed,
    body: FetchedBody,
) -> PollResult:
    new = revised = skipped = 0
    fetched_at = clock.now()  # when we actually saw it: the availability clock (M9.14)
    sighting = Fetch(
        fetched_url=spec.feed_url,
        fetched_at=fetched_at,
        http_status=200,
        payload=body.content,
        content_type=spec.content_type,
    )
    async with factory() as session:
        for item in feed.items:
            try:
                async with session.begin_nested():
                    result = await observe_item(
                        session, store, spec.source_id, item, sighting, record_unchanged=False
                    )
            except InvalidItemError:
                skipped += 1
                continue
            except DBAPIError as exc:
                if exc.connection_invalidated:
                    raise  # the database went away: not this item's fault
                skipped += 1  # the database will not hold it (an id too long to index, say)
                continue
            if result.outcome is Outcome.NEW:
                new += 1
            elif result.outcome is Outcome.REVISED:
                revised += 1
        skipped += feed.skipped
        cursor = await _cursor(session, spec)
        cursor.etag = body.etag
        cursor.last_modified = body.last_modified
        cursor.last_attempt_at = fetched_at
        cursor.last_success_at = fetched_at
        cursor.last_http_status = 200
        cursor.last_error = None
        cursor.consecutive_failures = 0
        cursor.circuit_open_until = None
        if new or revised:
            cursor.last_new_item_at = fetched_at
        since_new = (
            (fetched_at - cursor.last_new_item_at).total_seconds()
            if cursor.last_new_item_at is not None
            else None
        )
        finished = clock.now()
        session.add(
            _run(
                spec,
                started,
                finished,
                PollOutcome.OK,
                http_status=200,
                items_seen=len(feed.items),
                items_new=new,
                items_revised=revised,
                items_skipped=skipped,
                payload_sha256=payload_hash(body.content),
            )
        )
        await session.commit()
    return PollResult(
        PollOutcome.OK,
        http_status=200,
        items_seen=len(feed.items),
        items_new=new,
        items_revised=revised,
        items_skipped=skipped,
        attempts=attempts,
        since_new_item_seconds=since_new,
    )
