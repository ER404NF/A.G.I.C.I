"""The data-quality figures of M8.109, per source. Unmapped and excluded data is counted and shown,
never hidden."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.models import (
    NormalizationRunRow,
    NormalizedFinancialFactRow,
    RawArtifactRow,
    RawFinancialFactRow,
    RegulatoryFiling,
)


async def data_quality(session: AsyncSession) -> dict[str, Any]:
    sources: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "filings_discovered": 0,
            "filings_parsed": 0,
            "facts_parsed": 0,
            "facts_normalized": 0,
            "facts_ambiguous": 0,
            "custom_tags": 0,
            "reconciliation_warnings": 0,
            "last_successful_ingestion": None,
            "parser_versions": [],
        }
    )
    for source, total, parsed in (
        await session.execute(
            select(
                RegulatoryFiling.source,
                func.count(),
                func.count().filter(RegulatoryFiling.parse_status == "PARSED"),
            ).group_by(RegulatoryFiling.source)
        )
    ).all():
        sources[source].update(filings_discovered=total, filings_parsed=parsed)

    for source, total, custom in (
        await session.execute(
            select(
                RegulatoryFiling.source,
                func.count(),
                func.count().filter(RawFinancialFactRow.is_custom_concept),
            )
            .join(RegulatoryFiling, RegulatoryFiling.filing_id == RawFinancialFactRow.filing_id)
            .group_by(RegulatoryFiling.source)
        )
    ).all():
        sources[source].update(facts_parsed=total, custom_tags=custom)

    for source, total, ambiguous, warned in (
        await session.execute(
            select(
                RegulatoryFiling.source,
                func.count(),
                func.count().filter(NormalizedFinancialFactRow.status == "AMBIGUOUS"),
                func.count().filter(
                    NormalizedFinancialFactRow.flags.contains(["RECONCILIATION_FAILED"])
                ),
            )
            .join(
                RegulatoryFiling,
                RegulatoryFiling.filing_id == NormalizedFinancialFactRow.filing_id,
            )
            .group_by(RegulatoryFiling.source)
        )
    ).all():
        sources[source].update(
            facts_normalized=total - ambiguous,
            facts_ambiguous=ambiguous,
            reconciliation_warnings=warned,
        )

    for source, retrieved, versions in (
        await session.execute(
            select(
                RawArtifactRow.source,
                func.max(RawArtifactRow.retrieved_at),
                func.array_agg(RawArtifactRow.parser_version.distinct()),
            )
            .where(RawArtifactRow.parser_status == "PARSED")
            .group_by(RawArtifactRow.source)
        )
    ).all():
        sources[source]["last_successful_ingestion"] = retrieved.astimezone(UTC).isoformat()
        sources[source]["parser_versions"] = sorted(v for v in versions if v)

    # excluded and unmapped facts are recorded per run; the newest run of each issuer counts
    excluded: dict[str, int] = defaultdict(int)
    mapping_versions: set[str] = set()
    newest = (
        select(NormalizationRunRow)
        .distinct(NormalizationRunRow.issuer_id)
        .order_by(NormalizationRunRow.issuer_id, NormalizationRunRow.started_at.desc())
    )
    for run in (await session.execute(newest)).scalars():
        mapping_versions.add(run.mapping_version)
        for status, count in (run.summary.get("excluded") or {}).items():
            excluded[status] += int(count)

    # M8.90: every raw artifact carries its hash, every normalized fact names the fact it came from
    artifacts, hashed = (
        await session.execute(
            select(
                func.count(), func.count().filter(func.length(RawArtifactRow.sha256) == 64)
            ).select_from(RawArtifactRow)
        )
    ).one()
    normalized, traced = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(
                    func.jsonb_array_length(NormalizedFinancialFactRow.source_fact_ids) > 0
                ),
            ).select_from(NormalizedFinancialFactRow)
        )
    ).one()

    return {
        "raw_hash_coverage": 1.0 if not artifacts else hashed / artifacts,
        "normalized_provenance_coverage": 1.0 if not normalized else traced / normalized,
        "sources": {name: sources[name] for name in sorted(sources)},
        "excluded_from_normalization": dict(sorted(excluded.items())),
        "facts_unmapped": excluded.get("UNMAPPED", 0),
        "mapping_versions": sorted(mapping_versions),
    }
