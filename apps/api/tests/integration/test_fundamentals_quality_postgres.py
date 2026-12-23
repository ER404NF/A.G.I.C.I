"""M8.109: the data-quality figures per source, over real PostgreSQL."""

from __future__ import annotations

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_api_postgres import store, world  # noqa: F401
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.quality import data_quality


async def test_every_figure_is_reported_per_source(
    factory: Factory,
    store: RawArtifactStore,  # noqa: F811
) -> None:
    await world(factory, store)
    async with factory() as session:
        report = await data_quality(session)
    sec = report["sources"]["SEC"]
    assert sec["filings_discovered"] == 3 and sec["filings_parsed"] == 3
    assert sec["facts_parsed"] >= sec["facts_normalized"] > 0
    assert sec["facts_ambiguous"] == 0 and sec["custom_tags"] >= 1
    assert sec["last_successful_ingestion"] and sec["parser_versions"]
    assert report["mapping_versions"] and "facts_unmapped" in report
    assert report["raw_hash_coverage"] == 1.0  # M8.90 thresholds 2 and 3
    assert report["normalized_provenance_coverage"] == 1.0
