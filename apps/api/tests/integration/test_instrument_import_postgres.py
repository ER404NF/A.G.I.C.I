"""Snapshot ingestion against a real PostgreSQL (throwaway schema)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments.import_service import ImportOutcome, import_snapshot
from trading_platform.instruments.models import InstrumentSourceRecord, SourceSnapshot
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import NASDAQ_LISTED_SOURCE_ID

FIXTURES = Path(__file__).parent.parent / "unit" / "instruments" / "fixtures"
T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)

_COLUMNS = ["Symbol", "Security Name", "Market Category", "Test Issue"]
_COLUMNS += ["Financial Status", "Round Lot Size", "ETF", "NextShares"]
HEADER = "|".join(_COLUMNS) + "\n"


def _snap(content: bytes, at: datetime = T0) -> RawSnapshot:
    return RawSnapshot(
        NASDAQ_LISTED_SOURCE_ID, "https://example.invalid/n.txt", content, at, "nasdaqlisted.txt"
    )


def _file(count: int) -> bytes:
    rows = "".join(f"S{i:03d}|Co {i} - Common Stock|Q|N|N|100|N|N\n" for i in range(count))
    return (HEADER + rows + "File Creation Time: 0910202623:00|||||||\n").encode()


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_good_snapshot_is_staged(factory: Factory, tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    data = (FIXTURES / "nasdaqlisted.txt").read_bytes()
    # fixture has 2/6 unparsable rows, which correctly trips the 5% gate
    result = await import_snapshot(factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(data))
    assert result.outcome is ImportOutcome.REJECTED

    result = await import_snapshot(factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(_file(50)))
    assert result.outcome is ImportOutcome.STAGED
    assert result.record_count == 50
    assert await _count(factory, InstrumentSourceRecord) == 50
    async with factory() as session:
        snapshots = (await session.execute(select(SourceSnapshot))).scalars().all()
    by_status = {s.ingest_status: s for s in snapshots}
    assert by_status["STAGED"].record_count == 50
    assert by_status["STAGED"].content_sha256 != by_status["REJECTED"].content_sha256
    assert store.verify(by_status["STAGED"].storage_path, by_status["STAGED"].content_sha256)


async def test_rejected_snapshot_stages_nothing_but_keeps_raw_file(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    html = b"<!DOCTYPE html><html><body>blocked</body></html>"
    result = await import_snapshot(factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(html))
    assert result.outcome is ImportOutcome.REJECTED
    assert result.report is not None and "NOT_A_DATA_FILE" in result.report.summary()
    assert await _count(factory, InstrumentSourceRecord) == 0
    async with factory() as session:
        row = (await session.execute(select(SourceSnapshot))).scalar_one()
    assert row.ingest_status == "REJECTED"
    assert "NOT_A_DATA_FILE" in (row.error_summary or "")
    assert store.read(row.storage_path) == html  # evidence retained


async def test_same_bytes_are_idempotent(factory: Factory, tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    first = await import_snapshot(factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(_file(20)))
    second = await import_snapshot(
        factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(_file(20), T0 + timedelta(hours=1))
    )
    assert second.outcome is ImportOutcome.UNCHANGED
    assert second.snapshot_id == first.snapshot_id
    assert await _count(factory, SourceSnapshot) == 1
    assert await _count(factory, InstrumentSourceRecord) == 20


async def test_large_record_drop_is_rejected(factory: Factory, tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    await import_snapshot(factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(_file(100)))
    truncated = await import_snapshot(
        factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(_file(70), T0 + timedelta(days=1))
    )
    assert truncated.outcome is ImportOutcome.REJECTED
    assert truncated.report is not None
    assert "RECORD_COUNT_DROP" in truncated.report.summary()
    # nothing from the truncated file reached staging
    assert await _count(factory, InstrumentSourceRecord) == 100

    small_drop = await import_snapshot(
        factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(_file(90), T0 + timedelta(days=2))
    )
    assert small_drop.outcome is ImportOutcome.STAGED
