from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from trading_platform.data_sources.contracts import TrustClass
from trading_platform.data_sources.providers.fedrss.mapper import map_item
from trading_platform.data_sources.providers.fedrss.parser import FedRssItem


def test_map_item_always_uses_primary_official_trust_class() -> None:
    item = FedRssItem(
        title="FOMC statement",
        link="https://www.federalreserve.gov/newsevents/pressreleases/monetary20260825a.htm",
        guid="https://www.federalreserve.gov/newsevents/pressreleases/monetary20260825a.htm",
        description="...",
        category="Monetary Policy",
        pub_date=parsedate_to_datetime("Tue, 25 Aug 2026 18:00:00 GMT"),
    )
    news = map_item(
        item,
        first_seen_at=datetime(2026, 8, 25, 18, 5, tzinfo=UTC),
        ingested_at=datetime(2026, 8, 25, 18, 5, 10, tzinfo=UTC),
    )
    assert news.trust_class is TrustClass.TIER_A_PRIMARY_OFFICIAL
    assert news.publisher == "Federal Reserve"
    assert news.source == "federal_reserve"
