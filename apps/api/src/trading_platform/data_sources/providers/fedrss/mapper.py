"""Map parsed Fed RSS items to the canonical NewsEventItem contract.

Always `trust_class=TIER_A_PRIMARY_OFFICIAL` (M0.20: the Fed's own
release outranks any article reporting on it). `first_seen_at`/
`ingested_at` are required, never defaulted — same discipline as every
other adapter that consumes a source with no vintage metadata of its own.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from trading_platform.data_sources.contracts import NewsEventItem, TrustClass
from trading_platform.data_sources.providers.fedrss.parser import FedRssItem


def map_item(
    item: FedRssItem,
    *,
    first_seen_at: datetime,
    ingested_at: datetime,
) -> NewsEventItem:
    return NewsEventItem(
        event_id=hashlib.sha256(item.guid.encode("utf-8")).hexdigest(),
        headline=item.title,
        publisher="Federal Reserve",
        source_url=item.link,
        published_at=item.pub_date,
        first_seen_at=first_seen_at,
        ingested_at=ingested_at,
        language="en",
        affected_instruments=[],
        source="federal_reserve",
        trust_class=TrustClass.TIER_A_PRIMARY_OFFICIAL,
    )
