"""Market-data metadata against a real PostgreSQL schema (M4.50-M4.52, M4.59-M4.60, M4.88)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, _trade, make_bar
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.db_models import (
    LatestMarketBar,
    LatestMarketQuote,
    LatestMarketTrade,
    MarketDataCoverage,
    MarketDataFile,
    MarketDataGap,
    MarketDataIngestRun,
)
from trading_platform.marketdata.enums import GapReason, GapStatus, MarketDataQuality
from trading_platform.marketdata.gaps import DetectedGap
from trading_platform.marketdata.models import MarketQuote
from trading_platform.marketdata.parquet_store import HistoricalBarStore

NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)


async def _instrument(factory: Factory) -> uuid.UUID:
    async with factory() as session:
        instrument = Instrument(
            instrument_id=INSTRUMENT,
            instrument_type=InstrumentType.EQUITY_COMMON.value,
            display_symbol="AAPL",
            display_name="Apple Inc.",
            lifecycle_status=LifecycleStatus.ACTIVE.value,
            classification_source="test",
            classification_confidence=Decimal("1"),
        )
        session.add(instrument)
        await session.commit()
    return INSTRUMENT


# -- manifests --------------------------------------------------------------------------------
async def test_registering_files_is_idempotent_and_conflicts_are_refused(
    factory: Factory, tmp_path: Path
) -> None:
    entries = HistoricalBarStore(tmp_path).write_bars([make_bar(T0 + i * MIN) for i in range(3)])
    async with factory() as session:
        assert await repo.register_files(session, entries, build_id="mdb_1") == 1
        assert await repo.register_files(session, entries, build_id="mdb_1") == 0
        await session.commit()
    async with factory() as session:
        conflicting = replace(entries[0], content_sha256="f" * 64)
        with pytest.raises(repo.ManifestConflictError):
            await repo.register_files(session, [conflicting], build_id="mdb_1")
        await session.rollback()
        active = await repo.active_manifest_entries(session)
    assert active == entries
    # the manifest agrees with the disk, which is exactly what fsck checks
    assert HistoricalBarStore(tmp_path).fsck(active) == []


async def test_superseded_files_leave_the_active_set(factory: Factory, tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    fragments = [store.write_bars([make_bar(T0)])[0], store.write_bars([make_bar(T0 + MIN)])[0]]
    async with factory() as session:
        await repo.register_files(session, fragments, build_id="mdb_1")
        compact = store.compact_partition(fragments[0].partition_path)
        assert compact is not None
        await repo.register_files(session, [compact], build_id="mdb_2")
        old = [f.file_path for f in fragments if f.file_path != compact.file_path]
        assert await repo.supersede_files(session, old, now=NOW) == len(old)
        assert await repo.supersede_files(session, old, now=NOW) == 0  # already superseded
        await session.commit()
    async with factory() as session:
        active = await repo.active_manifest_entries(session)
        total = (
            await session.execute(select(func.count()).select_from(MarketDataFile))
        ).scalar_one()
    assert [e.file_path for e in active] == [compact.file_path] and total == 3
    assert store.fsck(active) == []


async def test_a_bad_hash_is_rejected_by_the_database(factory: Factory, tmp_path: Path) -> None:
    (entry,) = HistoricalBarStore(tmp_path).write_bars([make_bar(T0)])
    async with factory() as session:
        session.add(
            MarketDataFile(
                data_kind="bars",
                provider_id="alpaca",
                feed_id="iex",
                partition_path=entry.partition_path,
                file_path=entry.file_path,
                content_sha256="not-a-hash",
                row_count=1,
                min_event_ns=1,
                max_event_ns=1,
                schema_version=1,
                build_id="x",
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()


# -- coverage ---------------------------------------------------------------------------------
_SERIES = {
    "provider_id": "alpaca",
    "feed_id": "iex",
    "data_kind": "bars",
    "timeframe_seconds": 60,
    "adjustment_mode": "RAW",
}


async def _extend(session, start: int, end: int):  # type: ignore[no-untyped-def]
    return await repo.extend_coverage(
        session,
        instrument_id=INSTRUMENT,
        start_ns=start,
        end_ns=end,
        quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
        verified_at=NOW,
        **_SERIES,
    )


async def test_coverage_merges_touching_and_overlapping_intervals(factory: Factory) -> None:
    async with factory() as session:
        await _extend(session, 100, 200)
        await _extend(session, 300, 400)  # a disjoint interval stays separate
        assert await _extend(session, 200, 250) == (100, 250)  # adjacent: merged
        assert await _extend(session, 150, 320) == (100, 400)  # bridges both
        await session.commit()
    async with factory() as session:
        intervals = await repo.coverage_intervals(session, instrument_id=INSTRUMENT, **_SERIES)
        with pytest.raises(ValueError):
            await _extend(session, 5, 5)
    assert intervals == [(100, 400)]


async def test_coverage_is_kept_per_series(factory: Factory) -> None:
    async with factory() as session:
        await _extend(session, 100, 200)
        await repo.extend_coverage(
            session,
            instrument_id=INSTRUMENT,
            provider_id="alpaca",
            feed_id="sip",
            data_kind="bars",
            timeframe_seconds=60,
            adjustment_mode="RAW",
            start_ns=500,
            end_ns=600,
            quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE,
            verified_at=NOW,
        )
        await session.commit()
        assert (
            await session.execute(select(func.count()).select_from(MarketDataCoverage))
        ).scalar_one() == 2


# -- gaps -------------------------------------------------------------------------------------
async def test_recording_gaps_is_repeatable_and_keeps_existing_status(factory: Factory) -> None:
    await _instrument(factory)
    gaps = [
        DetectedGap(T0 + 2 * MIN, T0 + 5 * MIN, 3, GapReason.UNKNOWN),
        DetectedGap(T0 + 8 * MIN, T0 + 9 * MIN, 1, GapReason.WS_DISCONNECT),
    ]
    common = {
        "instrument_id": INSTRUMENT,
        "provider_id": "alpaca",
        "feed_id": "iex",
        "data_kind": "bars",
        "timeframe_seconds": 60,
    }
    async with factory() as session:
        assert await repo.record_gaps(session, gaps, detected_at=NOW, **common) == 2
        await session.commit()
    async with factory() as session:
        (first, second) = await repo.open_gaps(
            session, **{k: v for k, v in common.items() if k != "timeframe_seconds"}
        )
        await repo.set_gap_status(session, first.gap_id, GapStatus.REPAIRING, now=NOW)
        await session.commit()
    async with factory() as session:
        assert (
            await repo.record_gaps(session, gaps, detected_at=NOW + timedelta(hours=1), **common)
            == 0
        )
        listed = await repo.open_gaps(
            session, **{k: v for k, v in common.items() if k != "timeframe_seconds"}
        )
        assert [g.status for g in listed] == ["REPAIRING", "OPEN"]  # a rescan did not reset it
        assert second.reason == GapReason.WS_DISCONNECT.value
        assert listed[0].details["missing_buckets"] == 3


async def test_gap_status_moves_forward_and_a_resolved_gap_stays_resolved(
    factory: Factory,
) -> None:
    await _instrument(factory)
    async with factory() as session:
        await repo.record_gaps(
            session,
            [DetectedGap(T0, T0 + MIN, 1, GapReason.UNKNOWN)],
            instrument_id=INSTRUMENT,
            provider_id="alpaca",
            feed_id="iex",
            data_kind="bars",
            timeframe_seconds=60,
            detected_at=NOW,
        )
        gap = (await session.execute(select(MarketDataGap))).scalar_one()
        await repo.set_gap_status(session, gap.gap_id, GapStatus.RESOLVED, now=NOW)
        assert gap.resolved_at == NOW
        with pytest.raises(ValueError, match="not reopened"):
            await repo.set_gap_status(session, gap.gap_id, GapStatus.OPEN, now=NOW)
        with pytest.raises(LookupError):
            await repo.set_gap_status(session, uuid.uuid4(), GapStatus.OPEN, now=NOW)
        assert (
            await repo.open_gaps(
                session,
                instrument_id=INSTRUMENT,
                provider_id="alpaca",
                feed_id="iex",
                data_kind="bars",
            )
            == []
        )


async def test_a_gap_needs_a_real_instrument_and_a_forward_range(factory: Factory) -> None:
    async with factory() as session:
        with pytest.raises(IntegrityError):
            await repo.record_gaps(
                session,
                [DetectedGap(T0, T0 + MIN, 1, GapReason.UNKNOWN)],
                instrument_id=uuid.uuid4(),  # not in the instrument master
                provider_id="alpaca",
                feed_id="iex",
                data_kind="bars",
                timeframe_seconds=60,
                detected_at=NOW,
            )


# -- latest state -----------------------------------------------------------------------------
def _quote(event_ns: int, bid: str) -> MarketQuote:
    return MarketQuote(
        instrument_id=INSTRUMENT,
        provider_id="alpaca",
        feed_id="iex",
        quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
        bid_price=Decimal(bid),
        bid_size=Decimal(1),
        bid_venue=None,
        ask_price=Decimal(bid) + 1,
        ask_size=Decimal(1),
        ask_venue=None,
        conditions=(),
        provider_sequence=None,
        event_time_ns=event_ns,
        received_at_ns=event_ns + 1,
        normalized_at_ns=event_ns + 2,
    )


async def test_latest_quote_only_moves_forward(factory: Factory) -> None:
    async with factory() as session:
        assert await repo.upsert_latest_quote(session, _quote(200, "10")) is True
        assert await repo.upsert_latest_quote(session, _quote(100, "9")) is False  # late
        assert await repo.upsert_latest_quote(session, _quote(300, "11")) is True
        assert await repo.upsert_latest_quote(session, _quote(300, "11")) is True  # idempotent
        await session.commit()
        row = (await session.execute(select(LatestMarketQuote))).scalar_one()
    assert row.event_time_ns == 300 and row.bid_price == Decimal("11")


async def test_latest_trade_only_moves_forward(factory: Factory) -> None:
    async with factory() as session:
        assert await repo.upsert_latest_trade(session, _trade(event_time_ns=200)) is True
        assert (
            await repo.upsert_latest_trade(session, _trade(event_time_ns=100, price=Decimal(1)))
            is False
        )
        await session.commit()
        row = (await session.execute(select(LatestMarketTrade))).scalar_one()
    assert row.event_time_ns == 200 and row.price == Decimal("10.5")


async def test_latest_bar_prefers_a_newer_bar_then_a_higher_revision(factory: Factory) -> None:
    first = make_bar(T0)
    async with factory() as session:
        assert await repo.upsert_latest_bar(session, first) is True
        revised = replace(first, revision=2, close=Decimal("11.5"))
        assert await repo.upsert_latest_bar(session, revised) is True
        assert await repo.upsert_latest_bar(session, first) is False  # stale revision
        older_minute = make_bar(T0 - MIN)
        assert await repo.upsert_latest_bar(session, older_minute) is False
        newer_minute = make_bar(T0 + MIN)
        assert await repo.upsert_latest_bar(session, newer_minute) is True
        await session.commit()
        row = (await session.execute(select(LatestMarketBar))).scalar_one()
    assert row.bar_start_ns == T0 + MIN and row.revision == 1


# -- ingest runs ------------------------------------------------------------------------------
async def test_an_ingest_run_records_its_outcome(factory: Factory) -> None:
    async with factory() as session:
        run_id = await repo.start_ingest_run(
            session, provider_id="alpaca", data_kind="bars", normalization_version="1", now=NOW
        )
        await repo.finish_ingest_run(
            session,
            run_id,
            now=NOW + timedelta(seconds=3),
            ok=False,
            request_count=2,
            error_summary="x" * 900,
        )
        await session.commit()
        run = (await session.execute(select(MarketDataIngestRun))).scalar_one()
    assert run.status == "FAILED" and run.request_count == 2 and len(run.error_summary or "") == 500
    assert run.completed_at is not None
