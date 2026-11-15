from datetime import UTC, datetime

from trading_platform.data_sources.ai_provenance import AiContextProvenance


def test_ai_context_provenance_matches_the_m041_example_shape() -> None:
    provenance = AiContextProvenance(
        source_id="sec_edgar",
        source_url="https://www.sec.gov/Archives/edgar/data/320193/example.htm",
        trust_class="TIER_A_PRIMARY_OFFICIAL",
        published_at=datetime(2026, 8, 1, tzinfo=UTC),
        first_seen_at=datetime(2026, 8, 1, 0, 0, 1, tzinfo=UTC),
        retrieved_at=datetime(2026, 9, 13, tzinfo=UTC),
        point_in_time_safe=True,
    )
    assert provenance.source_id == "sec_edgar"
    assert provenance.point_in_time_safe is True


def test_ai_context_provenance_allows_missing_published_at() -> None:
    """M0.36: 'retain published_at=null, always record first_seen_at' — the
    same rule applies to the AI-facing provenance envelope."""
    provenance = AiContextProvenance(
        source_id="gdelt",
        trust_class="TIER_C_OPEN_AGGREGATOR",
        published_at=None,
        first_seen_at=datetime(2026, 9, 13, tzinfo=UTC),
        retrieved_at=datetime(2026, 9, 13, tzinfo=UTC),
        point_in_time_safe=False,
    )
    assert provenance.published_at is None
