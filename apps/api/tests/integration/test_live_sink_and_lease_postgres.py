"""Live sink (bus + bars + latest + gaps) and the single-owner lease against real PostgreSQL
(M4.66-M4.68)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_bus import FakeResolver, quote
from tests.unit.marketdata.test_canonical_models import MIN, T0, _trade
from trading_platform.core.config import get_settings
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.bus import Channel, MarketDataBus
from trading_platform.marketdata.db_models import (
    LatestMarketBar,
    LatestMarketQuote,
    LatestMarketTrade,
    MarketDataGap,
)
from trading_platform.marketdata.enums import GapReason
from trading_platform.marketdata.freshness import ConnectionState
from trading_platform.marketdata.ingest import ingest_bars
from trading_platform.marketdata.lease import LiveManagerLease, lease_key
from trading_platform.marketdata.live_manager import GapNotice
from trading_platform.marketdata.live_sink import LiveMarketSink, StreamSource
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.contracts import ProviderEvent

NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
BTC = uuid.UUID(int=77)


async def _instrument(factory: Factory) -> None:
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


def _sink(bus: MarketDataBus | None = None, **kw) -> LiveMarketSink:  # type: ignore[no-untyped-def]
    return LiveMarketSink(
        bus=bus or MarketDataBus(FakeResolver()),
        clock_ns=lambda: T0 + 10 * MIN,
        source=StreamSource("coinbase_exchange", "ws"),
        symbol_to_instrument=lambda s: BTC if s == "BTC-USD" else None,
        streamed_instruments=lambda: [BTC],
        **kw,
    )


def _btc_trade(second: int, price: str, trade_id: str):  # type: ignore[no-untyped-def]
    ns = T0 + second * NS_PER_SECOND
    return _trade(
        instrument_id=BTC,
        provider_id="coinbase_exchange",
        feed_id="ws",
        provider_trade_id=trade_id,
        price=Decimal(price),
        event_time_ns=ns,
        received_at_ns=ns + 1,
        normalized_at_ns=ns + 2,
    )


def test_trades_become_local_bars_and_coalesce_latest_state() -> None:
    sink = _sink()
    sink.on_events([ProviderEvent(trade=_btc_trade(s, str(10 + s), f"t{s}")) for s in (1, 5, 30)])
    sink.on_events([ProviderEvent(quote=quote(str(q), instrument=BTC)) for q in (1, 2, 3)])
    assert (
        sink.stats.events == 6 and sink.stats.latest_coalesced == 2 + 2 + 2
    )  # 3 trades->1, 3 quotes->1, 3 bar revisions->1
    bars = sink.drain_bars()
    assert bars and bars[-1].revision == 3 and bars[-1].close == Decimal(40)
    assert sink.drain_bars() == []  # drained once


def test_provider_bars_are_stored_and_not_rebuilt_from_trades() -> None:
    from tests.unit.marketdata.test_canonical_models import make_bar

    sink = _sink(build_bars_from_trades=False)
    sink.on_events(
        [
            ProviderEvent(bar=make_bar(T0, instrument_id=BTC)),
            ProviderEvent(trade=_btc_trade(1, "10", "a")),
        ]
    )
    assert [b.revision for b in sink.drain_bars()] == [1] and sink.stats.bars_built == 0


def test_the_sink_publishes_to_the_bus_without_blocking_and_tracks_state() -> None:
    bus = MarketDataBus(FakeResolver())
    client = bus.connect("c")
    bus._clients["c"].subscriptions.update({(BTC, Channel.TRADE), (BTC, Channel.BAR_1M)})
    sink = _sink(bus)
    sink.on_events([ProviderEvent(trade=_btc_trade(1, "10", "a"))])
    assert [e["type"] for e in client.drain()] == [
        "trade",
        "bar",
    ]  # the local bar is fanned out too...
    sink.on_state(ConnectionState.RECONNECTING)
    assert sink.state is ConnectionState.RECONNECTING


def test_writer_overflow_drops_the_oldest_bars_explicitly_and_raises_a_gap() -> None:
    from tests.unit.marketdata.test_canonical_models import make_bar

    sink = _sink(build_bars_from_trades=False, writer_max=3)
    sink.on_events([ProviderEvent(bar=make_bar(T0 + i * MIN, instrument_id=BTC)) for i in range(6)])
    kept = sink.drain_bars()
    assert [b.bar_start_ns for b in kept] == [T0 + i * MIN for i in (3, 4, 5)]
    assert sink.stats.bars_dropped == 3 and sink.stats.gaps_raised == 1  # loss is never silent


def test_disconnect_and_sequence_gaps_map_to_instruments() -> None:
    sink = _sink()
    sink.on_gap(GapNotice(T0 + 5 * NS_PER_SECOND, T0 + 3 * MIN, GapReason.WS_DISCONNECT))
    sink.on_gap(
        GapNotice(
            T0 + 4 * MIN, None, GapReason.SEQUENCE_GAP, "BTC-USD missing 1-2", symbol="BTC-USD"
        )
    )
    sink.on_gap(GapNotice(T0, None, GapReason.SEQUENCE_GAP, "DOGE-USD missing", symbol="DOGE-USD"))
    assert sink.stats.gaps_raised == 2  # the unmapped product raised nothing


async def test_flush_writes_only_the_newest_latest_state_and_persists_gaps(
    factory: Factory,
) -> None:
    await _instrument(factory)
    sink = _sink()
    sink.on_events([ProviderEvent(trade=_btc_trade(s, str(10 + s), f"t{s}")) for s in (1, 5, 30)])
    sink.on_events(
        [ProviderEvent(quote=quote(str(q), event_ns=T0 + q, instrument=BTC)) for q in (1, 2, 3)]
    )
    sink.on_gap(GapNotice(T0 + 5 * NS_PER_SECOND, T0 + 3 * MIN, GapReason.WS_DISCONNECT))
    async with factory() as session:
        assert await sink.flush_latest(session) == 3  # ONE quote + ONE trade + ONE bar row
        assert await sink.flush_gaps(session, now=NOW) == 1
        await session.commit()
        quote_row = (await session.execute(select(LatestMarketQuote))).scalar_one()
        trade_row = (await session.execute(select(LatestMarketTrade))).scalar_one()
        bar_row = (await session.execute(select(LatestMarketBar))).scalar_one()
        gap = (await session.execute(select(MarketDataGap))).scalar_one()
    assert quote_row.bid_price == Decimal(3) and trade_row.price == Decimal(40)
    assert bar_row.revision == 3 and bar_row.close == Decimal(40)
    assert (gap.provider_id, gap.feed_id, gap.reason, gap.status) == (
        "coinbase_exchange",
        "ws",
        "WS_DISCONNECT",
        "OPEN",
    )
    assert gap.start_ns == T0 and gap.end_ns == T0 + 3 * MIN  # whole buckets around the outage
    async with factory() as session:
        assert (
            await sink.flush_latest(session) == 0 and await sink.flush_gaps(session, now=NOW) == 0
        )


async def test_drained_bars_go_through_the_canonical_writer(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    sink = _sink()
    sink.on_events(
        [
            ProviderEvent(trade=_btc_trade(1, "10", "a")),
            ProviderEvent(trade=_btc_trade(61, "11", "b")),
        ]
    )
    result = await ingest_bars(factory, HistoricalBarStore(tmp_path), sink.drain_bars(), now=NOW)
    assert result.bars_written == 2 and result.new_files == 1
    async with factory() as session:
        count = (
            await session.execute(select(func.count()).select_from(LatestMarketBar))
        ).scalar_one()
    assert count == 0  # canonical write and latest-state flush are separate paths


# -- lease ------------------------------------------------------------------------------------
def _engine():  # type: ignore[no-untyped-def]
    return create_async_engine(get_settings().database.dsn)


async def test_only_one_process_owns_the_live_streams_and_a_dead_owner_frees_the_lease(
    factory: Factory,
) -> None:
    name = f"test_lease_{uuid.uuid4().hex}"
    first_engine, second_engine = _engine(), _engine()
    try:
        first, second = LiveManagerLease(first_engine, name), LiveManagerLease(second_engine, name)
        assert await first.acquire() is True and first.held
        assert await first.acquire() is True  # re-acquiring our own lease is a no-op
        assert await second.acquire() is False and not second.held  # duplicate streams never start
        assert await first.is_still_held() is True

        await first.release()
        assert first.held is False and await first.is_still_held() is False
        assert await second.acquire() is True  # released -> another process may take over

        # a crashed owner: its connection dies, the database drops the lock by itself
        await second._connection.invalidate()  # type: ignore[union-attr]
        assert await second.is_still_held() is False and second.held is False
        third = LiveManagerLease(first_engine, name)
        assert await third.acquire() is True
        await third.release()
    finally:
        await first_engine.dispose()
        await second_engine.dispose()


async def test_releasing_a_lease_whose_connection_broke_does_not_raise_and_frees_the_lock(
    factory: Factory,
) -> None:
    name = f"test_lease_{uuid.uuid4().hex}"
    owner_engine, other_engine, killer_engine = _engine(), _engine(), _engine()
    try:
        owner, other = LiveManagerLease(owner_engine, name), LiveManagerLease(other_engine, name)
        assert await owner.acquire() is True
        connection = owner._connection
        assert connection is not None
        pid = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        async with killer_engine.begin() as admin:
            await admin.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        await owner.release()  # the unlock cannot run on a dead connection: it must not raise
        assert owner.held is False
        assert await other.acquire() is True  # and the lock did not stay behind in a pooled one
        await other.release()
    finally:
        await owner_engine.dispose()
        await other_engine.dispose()
        await killer_engine.dispose()


async def test_a_query_cancelled_on_the_lease_connection_still_lets_it_be_released(
    factory: Factory,
) -> None:
    import asyncio

    name = f"test_lease_{uuid.uuid4().hex}"
    engine_a, engine_b = _engine(), _engine()
    try:
        owner, other = LiveManagerLease(engine_a, name), LiveManagerLease(engine_b, name)
        assert await owner.acquire() is True
        connection = owner._connection
        assert connection is not None
        slow = asyncio.create_task(connection.execute(text("SELECT pg_sleep(30)")))
        await asyncio.sleep(0.2)
        slow.cancel()  # what cancelling a lease check mid-query does to the connection
        await asyncio.gather(slow, return_exceptions=True)
        await owner.release()  # must not raise, and must free the lock
        assert await other.acquire() is True
        await other.release()
    finally:
        await engine_a.dispose()
        await engine_b.dispose()


async def test_a_failed_unlock_on_a_healthy_connection_never_leaves_the_lock_in_the_pool(
    factory: Factory,
) -> None:
    name = f"test_lease_{uuid.uuid4().hex}"
    engine_a, engine_b = _engine(), _engine()
    try:
        owner, other = LiveManagerLease(engine_a, name), LiveManagerLease(engine_b, name)
        assert await owner.acquire() is True
        connection = owner._connection
        assert connection is not None

        class RefusesTheUnlock:
            """The real, healthy connection; only the unlock statement is refused."""

            async def execute(self, statement, *args, **kwargs):  # type: ignore[no-untyped-def]
                if "pg_advisory_unlock" in str(statement):
                    raise RuntimeError("the unlock failed")
                return await connection.execute(statement, *args, **kwargs)

            async def invalidate(self) -> None:
                await connection.invalidate()

            async def close(self) -> None:
                await connection.close()

        owner._connection = RefusesTheUnlock()  # type: ignore[assignment]
        await owner.release()  # the connection itself is fine, the unlock was refused
        # a pooled connection would still HOLD the session lock; a discarded one does not
        assert await other.acquire() is True
        await other.release()
    finally:
        await engine_a.dispose()
        await engine_b.dispose()


async def test_releasing_never_raises_even_when_discarding_the_connection_fails(
    factory: Factory,
) -> None:
    engine = _engine()
    try:
        lease = LiveManagerLease(engine, f"test_lease_{uuid.uuid4().hex}")
        assert await lease.acquire() is True
        real = lease._connection
        assert real is not None

        class EverythingFails:
            async def execute(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                raise RuntimeError("the unlock failed")

            async def invalidate(self) -> None:
                raise RuntimeError("and the connection cannot even be discarded")

        lease._connection = EverythingFails()  # type: ignore[assignment]
        await lease.release()  # a shutdown must not be stopped by a lease it cannot let go of
        assert lease.held is False
        await real.invalidate()  # clean up the real connection ourselves
    finally:
        await engine.dispose()


async def test_a_normal_release_hands_the_connection_back_to_the_pool(factory: Factory) -> None:
    engine = _engine()
    try:
        lease = LiveManagerLease(engine, f"test_lease_{uuid.uuid4().hex}")
        assert await lease.acquire() is True
        assert engine.pool.checkedout() == 1  # held for as long as the lease is
        await lease.release()
        assert engine.pool.checkedout() == 0  # and not leaked afterwards
    finally:
        await engine.dispose()


def test_the_lease_key_is_stable_and_specific_to_its_name() -> None:
    assert lease_key("market_data_live_manager") == lease_key("market_data_live_manager")
    assert lease_key("a") != lease_key("b") and -(2**63) <= lease_key("a") < 2**63
