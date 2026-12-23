"""Remove market data that an earlier build stored although it may only be held in memory.

Run by the installed app on its own database. A checkout run from source is left alone: that
database belongs to whoever runs it.
"""

from __future__ import annotations

import logging

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.marketdata.db_models import (
    LatestMarketBar,
    LatestMarketQuote,
    LatestMarketTrade,
    MarketDataCoverage,
    MarketDataFile,
    MarketDataGap,
)
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.session_memory import MEMORY_ONLY_PROVIDERS

logger = logging.getLogger(__name__)

_TABLES = (
    LatestMarketQuote,
    LatestMarketTrade,
    LatestMarketBar,
    MarketDataCoverage,
    MarketDataGap,
    MarketDataFile,
)


async def purge_memory_only(
    factory: async_sessionmaker[AsyncSession], store: HistoricalBarStore
) -> int:
    """How many files went. The files go first: a crash in between leaves rows, so the next
    start finds them and finishes."""

    async with factory() as session, session.begin():
        paths = (
            await session.scalars(
                select(MarketDataFile.file_path).where(
                    MarketDataFile.provider_id.in_(MEMORY_ONLY_PROVIDERS)
                )
            )
        ).all()
        removed = store.remove_files(paths)
        for table in _TABLES:
            await session.execute(delete(table).where(table.provider_id.in_(MEMORY_ONLY_PROVIDERS)))
    if removed:
        logger.info("removed %d stored price files that may not be kept", removed)
    return removed
