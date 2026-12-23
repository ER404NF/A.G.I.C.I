"""Deciding which feeds to poll now, and polling them politely (M9.42 steps 20 and 7-8).

A cycle looks at every enabled feed and polls the ones that are DUE: never polled, or last attempted
at least one poll interval ago. Feeds are polled one at a time, official sources before news
publishers and, within a class, the longest-waiting first, so a slow or failing source can delay
others only by its own timeout. A minimum gap between two requests to the same HOST keeps the
poller polite even when several feeds share one (the Fed publishes four).

A feed whose circuit is open is not skipped silently: ``poll_feed`` records the paused poll, so the
record shows we looked and chose to wait. ``force`` makes every feed due (for a manual poll) but
never overrides a circuit: a breaker that opened because the source refused us stays open.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.core.clock import Clock
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.collector import FeedSpec, PollPolicy, PollResult, poll_feed
from trading_platform.news.models import AUTHORITY_CLASSES, SourceCursor
from trading_platform.news.registry import FeedConfig, NewsConfig, SourceConfig

DEFAULT_HOST_GAP = timedelta(seconds=5)  # the ECB's robots.txt asks for 5 (read 2026-12-23)


@dataclass(frozen=True)
class FeedPlan:
    source: SourceConfig
    feed: FeedConfig

    @property
    def spec(self) -> FeedSpec:
        return FeedSpec(self.source.source_id, self.feed.url, self.feed.summary_chars)


@dataclass(frozen=True)
class CycleEntry:
    source_id: str
    feed_url: str
    result: PollResult


def plans(config: NewsConfig, only_source: str | None = None) -> list[FeedPlan]:
    return [
        FeedPlan(source, feed)
        for source in config.enabled_sources()
        if only_source is None or source.source_id == only_source
        for feed in source.feeds
    ]


def is_due(plan: FeedPlan, cursor: SourceCursor | None, now: datetime) -> bool:
    if cursor is None or cursor.last_attempt_at is None:
        return True
    waited = now - cursor.last_attempt_at
    # an attempt in the future means the computer's clock was wrong then: do not wait for that day
    return waited < timedelta(0) or waited >= timedelta(seconds=plan.feed.poll_interval_seconds)


def order_plans(
    candidates: list[tuple[FeedPlan, SourceCursor | None]],
) -> list[tuple[FeedPlan, SourceCursor | None]]:
    """Official sources first (the order of ``AUTHORITY_CLASSES``), then whoever has waited longest;
    a feed never attempted counts as having waited longest."""

    rank = {name: i for i, name in enumerate(AUTHORITY_CLASSES)}
    epoch = datetime.min

    def key(item: tuple[FeedPlan, SourceCursor | None]) -> tuple[int, datetime, str]:
        plan, cursor = item
        attempted = None if cursor is None else cursor.last_attempt_at
        return (
            rank[plan.source.authority_class],
            attempted.astimezone(UTC).replace(tzinfo=None) if attempted else epoch,
            plan.feed.url,
        )

    return sorted(candidates, key=key)


async def run_cycle(
    factory: async_sessionmaker[AsyncSession],
    store: RawArtifactStore,
    fetcher: HttpDirectoryFetcher,
    config: NewsConfig,
    *,
    clock: Clock,
    only_source: str | None = None,
    force: bool = False,
    host_gap: timedelta = DEFAULT_HOST_GAP,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    policy: PollPolicy | None = None,
    on_error: Callable[[FeedPlan, Exception], None] | None = None,
) -> list[CycleEntry]:
    """Poll every due feed once. Returns what happened to each, in the order they were polled.

    With ``on_error``, an unexpected failure of one feed is handed to it and the next feed is still
    polled; without it the failure is raised."""

    wanted = plans(config, only_source)
    async with factory() as session:
        cursors = {
            (c.source_id, c.feed_url): c
            for c in (await session.execute(select(SourceCursor))).scalars()
        }
    now = clock.now()
    due = [
        (plan, cursors.get((plan.source.source_id, plan.feed.url)))
        for plan in wanted
        if force or is_due(plan, cursors.get((plan.source.source_id, plan.feed.url)), now)
    ]
    last_request: dict[str, datetime] = {}
    entries: list[CycleEntry] = []
    for plan, _cursor in order_plans(due):
        previous = last_request.get(plan.feed.host)
        if previous is not None:
            wait = host_gap - (clock.now() - previous)
            if wait > timedelta(0):
                await sleep(wait.total_seconds())
        try:
            result = await poll_feed(
                factory, store, fetcher, plan.spec, clock=clock, sleep=sleep, policy=policy
            )
        except Exception as exc:
            if on_error is None:
                raise
            on_error(plan, exc)
            continue
        finally:
            last_request[plan.feed.host] = clock.now()
        entries.append(CycleEntry(plan.source.source_id, plan.feed.url, result))
    return entries
