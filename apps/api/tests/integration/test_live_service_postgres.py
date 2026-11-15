"""The live service end to end with the fake WebSocket, real PostgreSQL, real Parquet and the
real lease (M4.66, M4.67, M4.142)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from tests.fakes.fake_market_ws import (
    ConnectionScript,
    Drop,
    FakeMarketWS,
    Silence,
    StopManager,
    fixture,
)
from tests.integration.conftest import Factory
from tests.unit.marketdata.test_bus import FakeResolver
from trading_platform.core.config import get_settings
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.bus import MarketDataBus
from trading_platform.marketdata.db_models import (
    LatestMarketTrade,
    MarketDataFile,
    MarketDataGap,
)
from trading_platform.marketdata.lease import LiveManagerLease
from trading_platform.marketdata.live_manager import LiveManager
from trading_platform.marketdata.live_service import LiveMarketService
from trading_platform.marketdata.live_sink import LiveMarketSink, StreamSource
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.messages import CoinbaseNormalizer
from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

BTC = uuid.UUID(int=77)
NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)


def _match(sequence: int, second: int, price: str = "64000.5", minute: int = 30) -> dict[str, Any]:
    stamp = f"2026-09-21T14:{minute:02d}:{second:02d}.000000Z"
    return dict(
        fixture("coinbase", "match"), sequence=sequence, trade_id=sequence, time=stamp, price=price
    )


async def _seed(factory: Factory) -> None:
    async with factory() as session:
        session.add(
            Instrument(
                instrument_id=BTC,
                instrument_type=InstrumentType.CRYPTO_SPOT_PAIR.value,
                display_symbol="BTC-USD",
                display_name="BTC-USD",
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="t",
                classification_confidence=Decimal("1"),
            )
        )
        await session.commit()


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000 * 10**9

    def __call__(self) -> int:
        self.now += 5_000_000
        return self.now


class NoSleep:
    async def __call__(self, seconds: float) -> None:
        await asyncio.sleep(0)


def build(
    factory: Factory, tmp_path: Path, scripts: list[ConnectionScript], lease: LiveManagerLease
):  # type: ignore[no-untyped-def]
    ws = FakeMarketWS(scripts)
    clock = Clock()
    budget = SubscriptionBudget()
    budget.want("BTC-USD", StreamPriority.ACTIVE_CHART)
    bus = MarketDataBus(FakeResolver())
    sink = LiveMarketSink(
        bus=bus,
        clock_ns=clock,
        source=StreamSource("coinbase_exchange", "ws"),
        symbol_to_instrument=lambda s: BTC if s == "BTC-USD" else None,
        streamed_instruments=lambda: [BTC],
    )
    manager = LiveManager(
        transport_factory=ws.factory,
        normalizer=CoinbaseNormalizer(lambda p: BTC if p == "BTC-USD" else None, clock_ns=clock),
        budget=budget,
        sink=sink,
        clock_ns=clock,
        sleep=NoSleep(),
        rng=lambda: 0.0,
    )
    ws.stop = manager.stop
    service = LiveMarketService(
        lease=lease,
        manager=manager,
        sink=sink,
        session_factory=factory,
        store=HistoricalBarStore(tmp_path),
        flush_interval_seconds=0.01,
        lease_check_seconds=0.05,
        now=lambda: NOW,
    )
    return service, ws, sink


def _lease(name: str) -> tuple[LiveManagerLease, Any]:
    engine = create_async_engine(get_settings().database.dsn)
    return LiveManagerLease(engine, name), engine


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_the_service_streams_stores_and_releases_the_lease(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed(factory)
    lease, engine = _lease(f"svc_{uuid.uuid4().hex}")
    try:
        script = ConnectionScript([_match(1, 1), _match(2, 20), _match(3, 59), StopManager()])
        service, ws, sink = build(factory, tmp_path, [script], lease)
        status = await service.run()
    finally:
        await engine.dispose()
    assert status.owner and not status.running and status.flush_failures == 0
    assert ws.log[:2] == ["connect", "subscribe:BTC-USD"]
    async with factory() as session:
        trade = (await session.execute(select(LatestMarketTrade))).scalar_one()
    assert trade.provider_trade_id == "3"  # only the newest trade was written as latest state
    assert status.bars_written == 1 and await _count(factory, MarketDataFile) == 1
    assert lease.held is False  # released on stop


async def test_a_second_process_does_not_start_duplicate_streams(
    factory: Factory, tmp_path: Path
) -> None:
    name = f"svc_{uuid.uuid4().hex}"
    owner, owner_engine = _lease(name)
    other, other_engine = _lease(name)
    try:
        assert await owner.acquire() is True
        service, ws, _ = build(factory, tmp_path, [ConnectionScript([StopManager()])], other)
        status = await service.run()
        assert status.owner is False and ws.transports == []  # it never connected to the provider
        await owner.release()
    finally:
        await owner_engine.dispose()
        await other_engine.dispose()


async def test_a_disconnect_becomes_a_persisted_gap_and_the_stream_resumes(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed(factory)
    lease, engine = _lease(f"svc_{uuid.uuid4().hex}")
    try:
        scripts = [
            ConnectionScript([_match(1, 1), Drop()]),
            ConnectionScript([_match(500, 30), StopManager()]),
        ]
        service, _, _ = build(factory, tmp_path, scripts, lease)
        status = await service.run()
    finally:
        await engine.dispose()
    assert status.flush_failures == 0
    async with factory() as session:
        gap = (await session.execute(select(MarketDataGap))).scalar_one()
    assert (gap.reason, gap.status, gap.provider_id) == (
        "WS_DISCONNECT",
        "OPEN",
        "coinbase_exchange",
    )


async def test_a_failing_bar_write_is_retried_and_nothing_is_lost(
    factory: Factory, tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    from trading_platform.marketdata import live_service as module

    await _seed(factory)
    lease, engine = _lease(f"svc_{uuid.uuid4().hex}")
    real_ingest = module.ingest_bars
    calls = {"n": 0}

    async def flaky(*args, **kwargs):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return await real_ingest(*args, **kwargs)

    monkeypatch.setattr(module, "ingest_bars", flaky)
    try:
        script = ConnectionScript([_match(1, 1), _match(2, 2), StopManager()])
        service, _, sink = build(factory, tmp_path, [script], lease)
        status = await service.run()
    finally:
        await engine.dispose()
    assert status.flush_failures >= 1 and "disk full" not in (
        status.last_error or ""
    )  # no raw text
    assert status.bars_written == 1 and calls["n"] >= 2  # the bar was retried, then written
    assert sink.stats.bars_dropped == 0 and await _count(factory, MarketDataFile) == 1


async def test_a_bar_the_store_cannot_hold_is_set_aside_and_the_others_are_still_written(
    factory: Factory, tmp_path: Path
) -> None:
    """Found live: one minute of Coinbase trades the store refused was retried every second
    for ever and held back every bar behind it. It is now counted and logged once, and the rest
    are stored."""

    await _seed(factory)
    lease, engine = _lease(f"svc_{uuid.uuid4().hex}")
    try:
        script = ConnectionScript(
            [_match(1, 1, "64000.1234567890123456789"), _match(2, 1, minute=31), StopManager()]
        )
        service, _, sink = build(factory, tmp_path, [script], lease)
        status = await service.run()
    finally:
        await engine.dispose()
    assert status.bars_rejected == 1  # the minute with a price of 19 decimals
    assert status.bars_written == 1  # the other minute was stored
    assert status.flush_failures == 0  # nothing was retried: a refusal is not a failure to retry
    assert sink.stats.bars_dropped == 0 and await _count(factory, MarketDataFile) == 1


async def test_a_failing_latest_write_is_restored_and_written_on_the_next_cycle(
    factory: Factory, tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    await _seed(factory)
    lease, engine = _lease(f"svc_{uuid.uuid4().hex}")
    real = repo.upsert_latest_trade
    state = {"failed": False}

    async def flaky(session, trade):  # type: ignore[no-untyped-def]
        if not state["failed"]:
            state["failed"] = True
            raise RuntimeError("db hiccup")
        return await real(session, trade)

    monkeypatch.setattr(repo, "upsert_latest_trade", flaky)
    try:
        service, _, _ = build(
            factory, tmp_path, [ConnectionScript([_match(1, 1), StopManager()])], lease
        )
        status = await service.run()
    finally:
        await engine.dispose()
    assert status.flush_failures == 1
    assert await _count(factory, LatestMarketTrade) == 1  # written after the retry


async def test_losing_the_lease_stops_the_streams(factory: Factory, tmp_path: Path) -> None:
    await _seed(factory)
    lease, engine = _lease(f"svc_{uuid.uuid4().hex}")
    try:
        # the stream stays up but silent: only the lease watchdog can end the service
        script = ConnectionScript([_match(1, 1), Silence()])
        service, ws, _ = build(factory, tmp_path, [script], lease)
        task = asyncio.create_task(service.run())
        for _ in range(200):
            await asyncio.sleep(0.01)
            if lease.held:
                break
        assert lease.held
        await lease._connection.invalidate()  # type: ignore[union-attr]  # the connection dies
        status = await asyncio.wait_for(task, timeout=5)
    finally:
        await engine.dispose()
    assert status.lease_lost is True and not status.running
