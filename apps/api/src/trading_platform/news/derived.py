"""Sources that are not fed by a polled feed (M9.1, M9.5).

SEC filings arrive through M8, which fetches and parses them; M9 turns each one into a news item and
an event. Their source is real and official but has no URL to poll, so it is defined here and not in
``news_sources.yaml``, and syncing the file must not switch it off.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.news.models import NewsSource


@dataclass(frozen=True)
class DerivedSource:
    source_id: str
    display_name: str
    authority_class: str
    copyright_policy: str = "METADATA_ONLY"


SEC_FILINGS = DerivedSource("sec_filings", "SEC filings", "PRIMARY_REGULATOR")
DERIVED_SOURCES: dict[str, DerivedSource] = {SEC_FILINGS.source_id: SEC_FILINGS}


async def ensure_derived_source(session: AsyncSession, source: DerivedSource) -> None:
    """Create the source row if it is missing. An existing row is left as it is, so a source the
    owner switched off stays off."""

    if await session.get(NewsSource, source.source_id) is None:
        session.add(
            NewsSource(
                source_id=source.source_id,
                display_name=source.display_name,
                authority_class=source.authority_class,
                copyright_policy=source.copyright_policy,
            )
        )
        await session.flush()
