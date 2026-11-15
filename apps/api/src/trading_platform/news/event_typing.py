"""Turning typed publisher items into events (M9.20, M9.42 steps 23-24).

An item no event holds yet is looked at: if its source's feed or one narrow headline rule says what
it is (``classification.py``), it becomes the single item of a new event of that type, available
from the moment the item was first seen. An item nothing supports stays an item and is looked at
again on the next run, because a rule may be added; it is never filed under ``OTHER``.

The type comes from the item's FIRST version (its first headline), never from a later edit, so an
event's type is a function of what was knowable when it became available. A later correction of
the headline does not retype it; re-examining events whose rule has changed is a separate,
deliberate act.

Several publishers' items about one real-world event are NOT merged here: each typed item is its own
event for now, which is why ``source_count`` is 1 until events can be merged (M9.17).
``duplicates.py`` reports the items that look like one story; it merges nothing.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.news.classification import classify
from trading_platform.news.derived import DERIVED_SOURCES
from trading_platform.news.models import (
    MarketEvent,
    MarketEventNews,
    NewsItem,
    NewsRevision,
    RawNewsObservation,
)
from trading_platform.news.registry import NewsConfig
from trading_platform.news.taxonomy import DISCOVERY_SOURCE_IDS, TAXONOMY_VERSION

_NAMESPACE = uuid.UUID("7a3d5c18-4b92-4e06-b1f7-2d8c0a9e6f34")


@dataclass(frozen=True)
class TypingResult:
    looked_at: int
    events_created: int
    untyped: int


def event_id_for_item(news_id: uuid.UUID) -> uuid.UUID:
    """Stable, so an item is the same event on every machine and every run."""

    return uuid.uuid5(_NAMESPACE, f"item|{news_id}")


async def type_items(session: AsyncSession, config: NewsConfig) -> TypingResult:
    defaults: dict[str, str] = {
        feed.url: feed.default_event_type
        for source in config.sources
        for feed in source.feeds
        if feed.default_event_type is not None
    }
    rows = (
        await session.execute(
            select(NewsItem, NewsRevision.title, RawNewsObservation.fetched_url)
            .join(
                NewsRevision,
                (NewsRevision.news_id == NewsItem.news_id) & (NewsRevision.revision_number == 1),
            )
            .outerjoin(
                RawNewsObservation,
                RawNewsObservation.observation_id == NewsRevision.observation_id,
            )
            .where(
                ~select(MarketEventNews.news_id)
                .where(MarketEventNews.news_id == NewsItem.news_id)
                .exists(),
                NewsItem.source_id.not_in([*DERIVED_SOURCES, *DISCOVERY_SOURCE_IDS]),
            )
            .order_by(NewsItem.first_observed_at, NewsItem.news_id)
        )
    ).all()

    created = untyped = 0
    for item, first_title, feed_url in rows:
        result = classify(
            item.source_id,
            first_title,
            feed_default=defaults.get(feed_url) if feed_url else None,
            authority_class=item.authority_class,
        )
        if result is None:
            untyped += 1
            continue
        event_id = event_id_for_item(item.news_id)
        session.add(
            MarketEvent(
                event_id=event_id,
                event_type=result.event_type.value,
                event_time=item.published_at,
                first_public_observed_at=item.first_observed_at,
                confidence=result.confidence.value,
                primary_source_news_id=item.news_id,
                classification_rule=result.rule,
                taxonomy_version=TAXONOMY_VERSION,
            )
        )
        await session.flush()
        session.add(MarketEventNews(event_id=event_id, news_id=item.news_id))
        created += 1
    await session.flush()
    return TypingResult(len(rows), created, untyped)
