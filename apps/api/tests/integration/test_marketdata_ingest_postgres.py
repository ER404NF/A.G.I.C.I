"""Bar ingest pipeline end to end: Parquet + manifest + coverage + gaps (M4.88-M4.90)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, make_bar
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.db_models import MarketDataFile, MarketDataIngestRun
from trading_platform.marketdata.enums import AdjustmentMode, GapReason
from trading_platform.marketdata.gaps import Explanation, continuous_expected_starts
from trading_platform.marketdata.ingest import (
    IngestRequest,
    SeriesKey,
    ingest_bars,
    run_fsck,
    series_key,
)
from trading_platform.marketdata.parquet_store import HistoricalBarStore

NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
KEY: SeriesKey = (INSTRUMENT, "alpaca", "iex", 60, AdjustmentMode.RAW)


async def _instrument(factory: Factory) -> None:
    async with factory() as session:
        session.add(
            Instrument(
                instrument_id=INSTRUMENT,
                instrument_type=InstrumentType.EQUITY_COMMON.value,
                display_symbol="AAPL",
                display_name="Apple Inc.",
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="test",
                classification_confidence=Decimal("1"),
            )
        )
        await session.commit()


def _minutes(indices: list[int]) -> list:  # type: ignore[type-arg]
    return [make_bar(T0 + i * MIN) for i in indices]


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_ingest_stores_files_manifest_coverage_and_a_run(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    store = HistoricalBarStore(tmp_path)
    result = await ingest_bars(factory, store, _minutes(list(range(10))), now=NOW)

    assert result.bars_written == 10 and result.new_files == 1 and result.gaps_recorded == 0
    assert result.coverage[KEY] == (T0, T0 + 10 * MIN)
    async with factory() as session:
        assert await repo.coverage_intervals(
            session,
            instrument_id=INSTRUMENT,
            provider_id="alpaca",
            feed_id="iex",
            data_kind="bars",
            timeframe_seconds=60,
            adjustment_mode="RAW",
        ) == [(T0, T0 + 10 * MIN)]
        run = (await session.execute(select(MarketDataIngestRun))).scalar_one()
    assert run.status == "SUCCEEDED" and run.row_count == 10
    assert await run_fsck(factory, store) == []
    read = store.read_bars(
        provider_id="alpaca",
        feed_id="iex",
        timeframe_seconds=60,
        instrument_id=INSTRUMENT,
        start_ns=T0,
        end_ns=T0 + 60 * MIN,
    )
    assert len(read) == 10


async def test_retrying_the_same_ingest_creates_no_duplicates(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    store = HistoricalBarStore(tmp_path)
    await ingest_bars(factory, store, _minutes(list(range(5))), now=NOW)
    again = await ingest_bars(
        factory, store, _minutes(list(range(5))), now=NOW + timedelta(hours=1)
    )
    assert again.new_files == 0
    assert await _count(factory, MarketDataFile) == 1
    assert len(list(tmp_path.rglob("*.parquet"))) == 1
    assert await run_fsck(factory, store) == []
    assert await _count(factory, MarketDataIngestRun) == 2  # both attempts are on record


async def test_missing_minutes_inside_the_window_become_gaps_and_a_backfill_resolves_them(
    factory: Factory, tmp_path: Path
) -> None:
    await _instrument(factory)
    store = HistoricalBarStore(tmp_path)
    expected = continuous_expected_starts(T0, T0 + 10 * MIN, 60)
    request = IngestRequest(
        window_start_ns=T0,
        window_end_ns=T0 + 10 * MIN,
        expected_starts={KEY: expected},
        explanations=[Explanation(T0 + 4 * MIN, T0 + 5 * MIN, GapReason.WS_DISCONNECT)],
    )
    first = await ingest_bars(
        factory, store, _minutes([0, 1, 2, 5, 6, 9]), now=NOW, request=request
    )
    assert first.gaps_recorded == 2  # minutes 3-4 and 7-8
    async with factory() as session:
        gaps = await repo.open_gaps(
            session, instrument_id=INSTRUMENT, provider_id="alpaca", feed_id="iex", data_kind="bars"
        )
    assert [(g.start_ns, g.end_ns, g.reason) for g in gaps] == [
        (T0 + 3 * MIN, T0 + 5 * MIN, "WS_DISCONNECT"),
        (T0 + 7 * MIN, T0 + 9 * MIN, "UNKNOWN"),
    ]

    # a repair fetch fills the first hole completely and the second only partly
    second = await ingest_bars(factory, store, _minutes([3, 4, 7]), now=NOW + timedelta(hours=1))
    assert second.gaps_resolved == 1
    async with factory() as session:
        remaining = await repo.open_gaps(
            session, instrument_id=INSTRUMENT, provider_id="alpaca", feed_id="iex", data_kind="bars"
        )
    assert [(g.start_ns, g.end_ns) for g in remaining] == [(T0 + 7 * MIN, T0 + 9 * MIN)]
    assert (
        len(
            store.read_bars(
                provider_id="alpaca",
                feed_id="iex",
                timeframe_seconds=60,
                instrument_id=INSTRUMENT,
                start_ns=T0,
                end_ns=T0 + 10 * MIN,
            )
        )
        == 9
    )  # nothing forward-filled: minute 8 is still absent


async def test_a_failed_ingest_is_recorded_and_registers_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    # no instrument row: recording the gap violates the foreign key, so the metadata
    # transaction fails AFTER the Parquet file was published
    store = HistoricalBarStore(tmp_path)
    expected = continuous_expected_starts(T0, T0 + 4 * MIN, 60)
    request = IngestRequest(expected_starts={KEY: expected})
    with pytest.raises(Exception):  # noqa: B017 - the driver's IntegrityError
        await ingest_bars(factory, store, _minutes([0, 3]), now=NOW, request=request)

    async with factory() as session:
        run = (await session.execute(select(MarketDataIngestRun))).scalar_one()
    assert run.status == "FAILED" and run.error_summary
    assert await _count(factory, MarketDataFile) == 0  # the transaction rolled back
    # the published file is an orphan that fsck reports rather than a silent inconsistency
    assert [i.kind for i in await run_fsck(factory, store)] == ["UNREGISTERED"]


async def test_one_run_never_blends_providers(factory: Factory, tmp_path: Path) -> None:
    await _instrument(factory)
    mixed = [make_bar(T0), make_bar(T0 + MIN, feed_id="sip")]
    with pytest.raises(ValueError, match="never blended"):
        await ingest_bars(factory, HistoricalBarStore(tmp_path), mixed, now=NOW)
    with pytest.raises(ValueError, match="nothing to ingest"):
        await ingest_bars(factory, HistoricalBarStore(tmp_path), [], now=NOW)
    assert await _count(factory, MarketDataIngestRun) == 0
    assert series_key(mixed[0]) != series_key(mixed[1]) and uuid.UUID(int=1) == INSTRUMENT


async def _fragmented(factory: Factory, store: HistoricalBarStore) -> str:
    await _instrument(factory)
    for step, indices in enumerate(([0, 1, 2], [3, 4], [5])):
        await ingest_bars(factory, store, _minutes(indices), now=NOW + timedelta(minutes=step))
    (directory,) = store.partitions_with_fragments()
    return directory


def _read_all(store: HistoricalBarStore) -> int:
    return len(
        store.read_bars(
            provider_id="alpaca",
            feed_id="iex",
            timeframe_seconds=60,
            instrument_id=INSTRUMENT,
            start_ns=T0,
            end_ns=T0 + 60 * MIN,
        )
    )


async def test_compaction_registers_the_new_file_before_the_old_ones_go(
    factory: Factory, tmp_path: Path
) -> None:
    from trading_platform.marketdata.ingest import compact_registered_partition

    store = HistoricalBarStore(tmp_path)
    directory = await _fragmented(factory, store)
    assert len(list((tmp_path / directory).glob("*.parquet"))) == 3

    outcome = await compact_registered_partition(factory, store, directory, now=NOW)
    assert outcome is not None and outcome.superseded == 3 and outcome.removed == 3
    assert len(list((tmp_path / directory).glob("*.parquet"))) == 1
    async with factory() as session:
        active = await repo.active_manifest_entries(session)
    assert [e.file_path for e in active] == [outcome.merged_file] and active[0].row_count == 6
    assert await run_fsck(factory, store) == []
    assert _read_all(store) == 6
    again = await compact_registered_partition(factory, store, directory, now=NOW)
    assert again is not None and again.superseded == 0 and again.removed == 0  # idempotent


async def test_a_crash_before_the_commit_is_reported_and_a_rerun_heals_it(
    factory: Factory, tmp_path: Path
) -> None:
    from trading_platform.marketdata.ingest import compact_registered_partition

    store = HistoricalBarStore(tmp_path)
    directory = await _fragmented(factory, store)
    store.plan_compaction(directory)  # merged file published, then the process "dies"
    assert [i.kind for i in await run_fsck(factory, store)] == ["UNREGISTERED"]
    assert _read_all(store) == 6  # reads stay correct: duplicates collapse by revision

    await compact_registered_partition(factory, store, directory, now=NOW)
    assert await run_fsck(factory, store) == []
    assert len(list((tmp_path / directory).glob("*.parquet"))) == 1


async def test_a_crash_after_the_commit_leaves_old_files_a_rerun_removes(
    factory: Factory, tmp_path: Path
) -> None:
    from trading_platform.marketdata.ingest import compact_registered_partition

    store = HistoricalBarStore(tmp_path)
    directory = await _fragmented(factory, store)
    planned = store.plan_compaction(directory)
    assert planned is not None
    entry, old = planned
    async with factory() as session:  # the transaction committed ...
        await repo.register_files(session, [entry], build_id="mdb_x")
        await repo.supersede_files(session, old, now=NOW)
        await session.commit()
    # ... but the process died before deleting the old files
    assert sorted(i.kind for i in await run_fsck(factory, store)) == ["UNREGISTERED"] * 3

    await compact_registered_partition(factory, store, directory, now=NOW)
    assert await run_fsck(factory, store) == []
    assert _read_all(store) == 6
