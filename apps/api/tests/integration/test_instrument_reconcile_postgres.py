"""Plan-then-apply reconciliation against a real PostgreSQL (throwaway schema)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments.import_service import ImportOutcome, import_snapshot
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentReconciliationCandidate,
    InstrumentStatusEvent,
    SourceSnapshot,
    Venue,
)
from trading_platform.instruments.reconcile_service import (
    SnapshotNotReconcilableError,
    apply_plan,
    build_plan,
)
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import NASDAQ_LISTED_SOURCE_ID

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
_COLUMNS = ["Symbol", "Security Name", "Market Category", "Test Issue"]
_COLUMNS += ["Financial Status", "Round Lot Size", "ETF", "NextShares"]
HEADER = "|".join(_COLUMNS) + "\n"


def _file(rows: list[tuple[str, str]]) -> bytes:
    body = "".join(f"{sym}|{name}|Q|N|N|100|N|N\n" for sym, name in rows)
    return (HEADER + body + "File Creation Time: 0910202623:00|||||||\n").encode()


def _many(prefix: str, n: int) -> list[tuple[str, str]]:
    return [(f"{prefix}{i:03d}", f"Company {prefix}{i} - Common Stock") for i in range(n)]


async def _import(
    factory: Factory, store: SnapshotStore, rows: list[tuple[str, str]], at: datetime
) -> uuid.UUID:
    snap = RawSnapshot(NASDAQ_LISTED_SOURCE_ID, "https://x.invalid/n", _file(rows), at, "n.txt")
    result = await import_snapshot(factory, store, NASDAQ_LISTED_SOURCE_ID, snap)
    assert result.outcome is ImportOutcome.STAGED
    return uuid.UUID(result.snapshot_id)


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_dry_run_writes_nothing_and_apply_creates_everything(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    rows = _many("A", 30)
    snapshot_id = await _import(factory, store, rows, T0)

    plan = await build_plan(factory, [snapshot_id])
    assert plan.summary()["creates"] == 30
    assert await _count(factory, Instrument) == 0  # dry run wrote nothing

    summary = await apply_plan(factory, plan, [snapshot_id], observed_at=T0)
    assert summary["creates"] == 30
    assert await _count(factory, Instrument) == 30
    assert await _count(factory, InstrumentAlias) == 30
    assert await _count(factory, InstrumentStatusEvent) == 30
    async with factory() as session:
        venue = (await session.execute(select(Venue))).scalar_one()
        event = (await session.execute(select(InstrumentStatusEvent))).scalars().first()
        snapshot = await session.get(SourceSnapshot, snapshot_id)
    assert venue.mic == "XNAS"
    assert event is not None and event.effective_at is None  # never fabricated
    assert snapshot is not None and snapshot.ingest_status == "RECONCILED"


async def test_second_snapshot_is_incremental_and_idempotent(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    first = await _import(factory, store, _many("A", 30), T0)
    await apply_plan(factory, await build_plan(factory, [first]), [first], observed_at=T0)

    rows = _many("A", 30)
    rows[0] = (rows[0][0], "Company A0 Renamed Corp Common Stock")
    rows.append(("NEW001", "Brand New Inc. - Common Stock"))
    second = await _import(factory, store, rows, T0 + timedelta(days=1))
    plan = await build_plan(factory, [second])
    assert plan.summary()["creates"] == 1
    assert plan.summary()["updates"] == 1
    assert plan.unchanged == 29
    await apply_plan(factory, plan, [second], observed_at=T0 + timedelta(days=1))

    assert await _count(factory, Instrument) == 31
    async with factory() as session:
        renamed = (
            await session.execute(select(Instrument).where(Instrument.display_symbol == "A000"))
        ).scalar_one()
    assert renamed.display_name == "Company A0 Renamed Corp Common Stock"
    assert await _count(factory, InstrumentStatusEvent) == 30 + 2  # NEW001 first-seen + rename


async def test_symbol_change_yields_candidate_not_merge(factory: Factory, tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    base = _many("A", 30) + [("OLDX", "Acme Holdings Inc. Common Stock")]
    first = await _import(factory, store, base, T0)
    await apply_plan(factory, await build_plan(factory, [first]), [first], observed_at=T0)

    changed = _many("A", 30) + [("NEWX", "Acme Holdings Inc. Common Stock")]
    second = await _import(factory, store, changed, T0 + timedelta(days=1))
    plan = await build_plan(factory, [second])
    await apply_plan(factory, plan, [second], observed_at=T0 + timedelta(days=1))

    assert await _count(factory, Instrument) == 32  # OLDX kept + NEWX new: no merge
    async with factory() as session:
        candidate = (await session.execute(select(InstrumentReconciliationCandidate))).scalar_one()
    assert candidate.candidate_type == "POSSIBLE_SYMBOL_CHANGE"
    assert candidate.status == "PENDING"
    assert candidate.evidence["auto_merge"] is False


async def test_only_staged_snapshots_reconcile_and_never_twice(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    snapshot_id = await _import(factory, store, _many("A", 10), T0)
    plan = await build_plan(factory, [snapshot_id])
    await apply_plan(factory, plan, [snapshot_id], observed_at=T0)
    with pytest.raises(SnapshotNotReconcilableError):
        await apply_plan(factory, plan, [snapshot_id], observed_at=T0)
    assert await _count(factory, Instrument) == 10  # the refused second apply wrote nothing
    with pytest.raises(SnapshotNotReconcilableError):
        await build_plan(factory, [uuid.uuid4()])


async def test_other_listed_act_cqs_and_nasdaq_symbols_are_all_stored_as_aliases(
    factory: Factory, tmp_path: Path
) -> None:
    from sqlalchemy import select

    from trading_platform.instruments.master_service import refresh_from_snapshot
    from trading_platform.instruments.models import InstrumentAlias
    from trading_platform.instruments.sources.us_listed import NASDAQ_OTHER_LISTED_SOURCE_ID

    data = (
        Path(__file__).parent.parent / "unit" / "instruments" / "fixtures" / "otherlisted.txt"
    ).read_bytes()
    snapshot = RawSnapshot(NASDAQ_OTHER_LISTED_SOURCE_ID, "file:///o", data, T0, "otherlisted.txt")
    result = await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), NASDAQ_OTHER_LISTED_SOURCE_ID, snapshot, now=T0
    )
    assert result.applied
    async with factory() as session:
        rows = (
            await session.execute(
                select(
                    InstrumentAlias.alias_type,
                    InstrumentAlias.alias_value,
                    InstrumentAlias.normalized_alias,
                )
            )
        ).all()
    brk = {(t, v) for t, v, n in rows if n == "BRK.B"}
    # ACT symbol (listing), CQS symbol and the Nasdaq spelling BRK/B all normalize to one key
    assert ("LISTING_SYMBOL", "BRK.B") in brk
    assert ("CQS_SYMBOL", "BRK.B") in brk
    assert ("NASDAQ_SYMBOL", "BRK/B") in brk
