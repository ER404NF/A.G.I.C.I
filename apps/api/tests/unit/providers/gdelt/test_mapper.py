from datetime import UTC, datetime

from trading_platform.data_sources.contracts import TrustClass
from trading_platform.data_sources.providers.gdelt.mapper import map_article, parse_seendate
from trading_platform.data_sources.providers.gdelt.models import GdeltArticle


def test_parse_seendate_handles_gdelts_compact_format() -> None:
    assert parse_seendate("20260719T004500Z") == datetime(2026, 7, 19, 0, 45, 0, tzinfo=UTC)


def test_map_article_always_uses_open_aggregator_trust_class() -> None:
    article = GdeltArticle(
        url="https://example.com/a",
        title="Some headline",
        seendate="20260719T004500Z",
        domain="example.com",
        language="English",
    )
    item = map_article(
        article,
        first_seen_at=datetime(2026, 7, 19, 1, 0, tzinfo=UTC),
        ingested_at=datetime(2026, 7, 19, 1, 0, 5, tzinfo=UTC),
    )
    assert item.trust_class is TrustClass.TIER_C_OPEN_AGGREGATOR
    assert item.publisher == "example.com"
    assert item.source == "gdelt"
