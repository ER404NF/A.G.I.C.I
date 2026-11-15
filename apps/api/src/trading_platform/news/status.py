"""What the database says about every configured feed, as input to the health rules (M9.38)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.news.health import FeedState, HealthReport, evaluate_health
from trading_platform.news.models import NewsIngestionRun, SourceCursor
from trading_platform.news.registry import NewsConfig


@dataclass(frozen=True)
class FeedStatus:
    source_id: str
    feed_url: str
    state: FeedState
    health: HealthReport
    items_last_24h: int
    failures_last_24h: int


async def feed_statuses(
    session: AsyncSession, config: NewsConfig, now: datetime
) -> list[FeedStatus]:
    """One entry per configured feed (enabled or not), in the file's order."""

    cursors = {
        (c.source_id, c.feed_url): c
        for c in (await session.execute(select(SourceCursor))).scalars()
    }
    day_ago = now - timedelta(hours=24)
    out: list[FeedStatus] = []
    for source in config.sources:
        for feed in source.feeds:
            cursor = cursors.get((source.source_id, feed.url))
            last_run = (
                await session.execute(
                    select(NewsIngestionRun.outcome)
                    .where(
                        NewsIngestionRun.source_id == source.source_id,
                        NewsIngestionRun.feed_url == feed.url,
                    )
                    .order_by(NewsIngestionRun.started_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            items, failures = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(NewsIngestionRun.items_new), 0)
                        + func.coalesce(func.sum(NewsIngestionRun.items_revised), 0),
                        func.count().filter(
                            NewsIngestionRun.outcome.in_(("FETCH_FAILED", "PARSE_FAILED"))
                        ),
                    ).where(
                        NewsIngestionRun.source_id == source.source_id,
                        NewsIngestionRun.feed_url == feed.url,
                        NewsIngestionRun.started_at >= day_ago,
                    )
                )
            ).one()
            state = FeedState(
                enabled=source.enabled,
                poll_interval_seconds=feed.poll_interval_seconds,
                last_success_at=cursor.last_success_at if cursor else None,
                last_attempt_at=cursor.last_attempt_at if cursor else None,
                last_new_item_at=cursor.last_new_item_at if cursor else None,
                consecutive_failures=cursor.consecutive_failures if cursor else 0,
                last_http_status=cursor.last_http_status if cursor else None,
                last_outcome=last_run,
                circuit_open_until=cursor.circuit_open_until if cursor else None,
            )
            out.append(
                FeedStatus(
                    source.source_id,
                    feed.url,
                    state,
                    evaluate_health(state, now),
                    int(items),
                    int(failures),
                )
            )
    return out
