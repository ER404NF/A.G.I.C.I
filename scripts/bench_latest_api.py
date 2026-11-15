"""Local benchmark for the M4.144 "latest-state API p95 <= 100ms" target.

    cd apps/api && uv run python ../../scripts/bench_latest_api.py

Unlike bench_market_data.py (deliberately DB-free), this measures the real thing the target is
about: ``MarketDataQueryService.get_latest`` against a REAL PostgreSQL database — the same
sequential per-instrument context/lineage/quote/trade/bar query path ``GET /market-data/latest``
calls (the HTTP/serialization layer on top is not included, consistent with how the OTHER M4.144
targets in bench_market_data.py measure the core logic, not a wire round trip).

Needs a real, reachable PostgreSQL (same ``Settings()`` as tests/integration/conftest.py); skips
loudly, not silently, if one is not configured. Everything runs in a throwaway schema, dropped
before exit, so it never touches real application data.
"""

from __future__ import annotations

import asyncio
import statistics
import sys
import tempfile
import time
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from trading_platform.core.config import Settings
from trading_platform.db.base import Base
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.db_models import (
    LatestMarketBar,
    LatestMarketQuote,
    LatestMarketTrade,
)
from trading_platform.marketdata.enums import BarSettlementState, MarketDataQuality
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.policy import DeploymentMode, SourcePolicy
from trading_platform.marketdata.providers.resolver import MarketDataResolver, ResolverConfig
from trading_platform.marketdata.query_service import MarketDataQueryService

PROVIDER_ID = "coinbase_exchange"
FEED_ID = "ws"
NOW_NS = 1_790_000_000 * 1_000_000_000


def p95(samples: list[float]) -> float:
    return statistics.quantiles(samples, n=20)[18] if len(samples) >= 20 else max(samples)


async def _seed(session, count: int) -> list[uuid.UUID]:  # type: ignore[no-untyped-def]
    ids = [uuid.uuid4() for _ in range(count)]
    for instrument_id in ids:
        session.add(
            Instrument(
                instrument_id=instrument_id,
                instrument_type=InstrumentType.CRYPTO_SPOT_PAIR.value,
                display_symbol=f"BENCH{instrument_id.hex[:8]}-USD",
                display_name="Benchmark instrument",
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="bench",
                classification_confidence=Decimal("1"),
            )
        )
        session.add(
            LatestMarketQuote(
                instrument_id=instrument_id,
                provider_id=PROVIDER_ID,
                feed_id=FEED_ID,
                bid_price=Decimal("100.10"),
                bid_size=Decimal("1"),
                ask_price=Decimal("100.20"),
                ask_size=Decimal("1"),
                event_time_ns=NOW_NS,
                received_at_ns=NOW_NS,
                quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE.value,
            )
        )
        session.add(
            LatestMarketTrade(
                instrument_id=instrument_id,
                provider_id=PROVIDER_ID,
                feed_id=FEED_ID,
                price=Decimal("100.15"),
                size=Decimal("2"),
                provider_trade_id="1",
                event_time_ns=NOW_NS,
                received_at_ns=NOW_NS,
                quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE.value,
            )
        )
        session.add(
            LatestMarketBar(
                instrument_id=instrument_id,
                provider_id=PROVIDER_ID,
                feed_id=FEED_ID,
                timeframe_seconds=60,
                bar_start_ns=NOW_NS,
                bar_end_ns=NOW_NS + 60_000_000_000,
                open=Decimal("100.00"),
                high=Decimal("100.30"),
                low=Decimal("99.90"),
                close=Decimal("100.15"),
                volume=Decimal("12.5"),
                revision=1,
                settlement_state=BarSettlementState.SETTLED_BY_POLICY.value,
                last_observed_at_ns=NOW_NS,
                quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE.value,
            )
        )
    await session.commit()
    return ids


async def bench(batch_size: int, repeats: int = 25) -> tuple[float, str | None]:
    settings = Settings()
    schema = f"bench_{uuid.uuid4().hex[:12]}"
    admin = create_async_engine(settings.database.dsn)
    async with admin.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(
        settings.database.dsn, connect_args={"options": f"-c search_path={schema},public"}
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda c: Base.metadata.create_all(c, checkfirst=False))
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

        factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with factory() as session:
            ids = await _seed(session, batch_size)

        resolver = MarketDataResolver(SourcePolicy(), ResolverConfig(alpaca_configured=False))
        store = HistoricalBarStore(Path(tempfile.mkdtemp(prefix="bench_latest_api_")))
        times: list[float] = []
        unavailable_reason: str | None = None
        for _ in range(repeats):
            async with factory() as session:
                service = MarketDataQueryService(
                    session,
                    store,
                    resolver,
                    SourcePolicy(),
                    deployment_mode=DeploymentMode.LOCAL_PERSONAL,
                )
                started = time.perf_counter()
                items = await service.get_latest(ids)
                times.append((time.perf_counter() - started) * 1000)
        if items and items[0].unavailable_reason:
            unavailable_reason = items[0].unavailable_reason
        return p95(times), unavailable_reason
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


async def main() -> None:
    try:
        Settings()
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        print(f"SKIP: no usable settings/secrets for a real PostgreSQL ({type(exc).__name__})")
        return
    for batch_size in (1, 50, 200):
        latency, unavailable = await bench(batch_size)
        note = (
            f"  (unavailable_reason={unavailable!r} - resolver found no source)"
            if unavailable
            else ""
        )
        print(f"latest API, {batch_size:>3} instruments: p95 = {latency:7.1f} ms (<=100){note}")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
