"""Map raw GDELT articles to the canonical NewsEventItem contract.

`first_seen_at`/`ingested_at` are required arguments (never defaulted),
since GDELT's `seendate` is the *publication* time GDELT observed, not
necessarily this system's own first-seen/ingestion time — same
discipline as the SEC/BLS/ECB adapters' required timestamp arguments.
"""

from __future__ import annotations

from datetime import UTC, datetime

from trading_platform.data_sources.contracts import NewsEventItem, TrustClass
from trading_platform.data_sources.providers.gdelt.dedup import dedup_key
from trading_platform.data_sources.providers.gdelt.models import GdeltArticle

_SEENDATE_FORMAT = "%Y%m%dT%H%M%SZ"


def parse_seendate(seendate: str) -> datetime:
    return datetime.strptime(seendate, _SEENDATE_FORMAT).replace(tzinfo=UTC)


def map_article(
    article: GdeltArticle,
    *,
    first_seen_at: datetime,
    ingested_at: datetime,
) -> NewsEventItem:
    return NewsEventItem(
        event_id=dedup_key(article.url),
        headline=article.title,
        publisher=article.domain,
        source_url=article.url,
        published_at=parse_seendate(article.seendate),
        first_seen_at=first_seen_at,
        ingested_at=ingested_at,
        language=article.language,
        affected_instruments=[],
        source="gdelt",
        trust_class=TrustClass.TIER_C_OPEN_AGGREGATOR,
    )
