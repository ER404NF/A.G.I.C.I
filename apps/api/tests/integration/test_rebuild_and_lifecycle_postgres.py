"""rebuild-from-snapshots and the manual lifecycle decision (M3.10, M3.8.3)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from tests.integration.conftest import Factory
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.instruments.enums import LifecycleStatus
from trading_platform.instruments.lifecycle import LifecycleError, set_lifecycle
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import (
    Instrument,
    InstrumentSearchDocument,
    InstrumentStatusEvent,
    Issuer,
    SourceSnapshot,
    Venue,
)
from trading_platform.instruments.rebuild import RebuildRefusedError, rebuild_from_snapshots
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import (
    ISO_MIC_SOURCE_ID,
    NASDAQ_LISTED_SOURCE_ID,
    NASDAQ_OTHER_LISTED_SOURCE_ID,
    SEC_SOURCE_ID,
)

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
_LISTED = (
    "Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares"
)
_OTHER = "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol"
FOOT = "File Creation Time: 0910202623:00|||||||\n"
ISO_HEADER = (
    "ISO COUNTRY CODE (ISO 3166),MIC,OPERATING MIC,OPRT/SGMT,"
    "MARKET NAME-INSTITUTION DESCRIPTION,STATUS"
)


def _nasdaq(extra: list[str] | None = None) -> bytes:
    rows = [f"A{i:03d}|Company A{i} - Common Stock|Q|N|N|100|N|N" for i in range(30)]
    rows.append("AAPL|Apple Inc. - Common Stock|Q|N|N|100|N|N")
    return (_LISTED + "\n" + "\n".join(rows + (extra or [])) + "\n" + FOOT).encode()


def _other() -> bytes:
    rows = [f"B{i:03d}|Company B{i} Common Stock|N|B{i:03d}|N|100|N|B{i:03d}" for i in range(30)]
    return (_OTHER + "\n" + "\n".join(rows) + "\n" + FOOT).encode()


def _iso() -> bytes:
    rows = [f"US,X{i:03d},X{i:03d},OPRT,MARKET {i},ACTIVE" for i in range(30)]
    rows.append("US,XNAS,XNAS,OPRT,NASDAQ STOCK MARKET,ACTIVE")
    return (ISO_HEADER + "\n" + "\n".join(rows) + "\n").encode()


def _sec() -> bytes:
    document = {
        "fields": ["cik", "name", "ticker", "exchange"],
        "data": [[320193, "Apple", "AAPL", "Nasdaq"]],
    }
    return json.dumps(document).encode()


async def _import(
    factory: Factory, root: Path, source: str, data: bytes, minutes: int
) -> str | None:
    at = T0 + timedelta(minutes=minutes)
    snap = RawSnapshot(source, "file:///x", data, at, "f.dat")
    result = await refresh_from_snapshot(factory, SnapshotStore(root), source, snap, now=at)
    return result.build_id


async def _wipe(factory: Factory) -> None:
    async with factory() as session:
        await session.execute(
            text(
                "TRUNCATE instruments, venues, issuers, source_snapshots, source_health "
                "RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()


async def _fingerprint(factory: Factory) -> dict[str, int]:
    async with factory() as session:
        out: dict[str, int] = {}
        for label, model in (
            ("instruments", Instrument),
            ("venues", Venue),
            ("issuers", Issuer),
            ("search", InstrumentSearchDocument),
            ("snapshots", SourceSnapshot),
        ):
            query = select(func.count()).select_from(model)
            out[label] = (await session.execute(query)).scalar_one()
        return out


async def _build_all(factory: Factory, root: Path) -> str | None:
    await _import(factory, root, ISO_MIC_SOURCE_ID, _iso(), 0)
    await _import(factory, root, NASDAQ_LISTED_SOURCE_ID, _nasdaq(), 1)
    await _import(factory, root, NASDAQ_OTHER_LISTED_SOURCE_ID, _other(), 2)
    return await _import(factory, root, SEC_SOURCE_ID, _sec(), 3)


async def test_rebuild_reproduces_the_same_master_and_build_id(
    factory: Factory, tmp_path: Path
) -> None:
    original_build = await _build_all(factory, tmp_path)
    before = await _fingerprint(factory)
    assert before["instruments"] == 61 and before["issuers"] == 1

    await _wipe(factory)
    assert (await _fingerprint(factory))["instruments"] == 0

    report = await rebuild_from_snapshots(factory, tmp_path)
    assert report.replayed == 4 and not report.skipped and not report.rejected
    assert await _fingerprint(factory) == before
    assert report.build_id == original_build  # deterministic from the same raw files


async def test_rebuild_refuses_a_database_that_already_has_a_master(
    factory: Factory, tmp_path: Path
) -> None:
    await _build_all(factory, tmp_path)
    with pytest.raises(RebuildRefusedError):
        await rebuild_from_snapshots(factory, tmp_path)


async def test_rebuild_skips_a_tampered_file_and_dry_run_writes_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    await _build_all(factory, tmp_path)
    await _wipe(factory)
    manifest = next(p for p in tmp_path.rglob("*.manifest.json") if "nasdaq_other" in str(p))
    stored = manifest.with_name(manifest.name.removesuffix(".manifest.json"))
    stored.write_bytes(stored.read_bytes() + b"tampered")

    dry = await rebuild_from_snapshots(factory, tmp_path, dry_run=True)
    assert len(dry.planned) == 3 and len(dry.skipped) == 1
    assert (await _fingerprint(factory))["instruments"] == 0

    report = await rebuild_from_snapshots(factory, tmp_path)
    assert report.replayed == 3 and "hash no longer matches" in report.skipped[0]
    assert (await _fingerprint(factory))["instruments"] == 31  # the Nasdaq file only


async def test_rebuild_can_be_limited_to_some_sources(factory: Factory, tmp_path: Path) -> None:
    await _build_all(factory, tmp_path)
    await _wipe(factory)
    report = await rebuild_from_snapshots(factory, tmp_path, source_ids=[ISO_MIC_SOURCE_ID])
    assert report.replayed == 1
    fingerprint = await _fingerprint(factory)
    assert fingerprint["instruments"] == 0 and fingerprint["venues"] == 31


async def _aapl(factory: Factory) -> Instrument:
    async with factory() as session:
        query = select(Instrument).where(Instrument.display_symbol == "AAPL")
        return (await session.execute(query)).scalar_one()


async def test_delisting_is_a_recorded_person_decision(factory: Factory, tmp_path: Path) -> None:
    await _import(factory, tmp_path, NASDAQ_LISTED_SOURCE_ID, _nasdaq(), 0)
    aapl = await _aapl(factory)
    async with factory() as session:
        previous = await set_lifecycle(
            session,
            aapl.instrument_id,
            LifecycleStatus.DELISTED,
            reason="  confirmed by notice 2026-09-20  ",
            now=T0,
        )
        await session.commit()
    assert previous is LifecycleStatus.ACTIVE
    async with factory() as session:
        current = await session.get(Instrument, aapl.instrument_id)
        assert current is not None and current.lifecycle_status == "DELISTED"
        events = (
            (
                await session.execute(
                    select(InstrumentStatusEvent).where(
                        InstrumentStatusEvent.event_type == "DELISTED"
                    )
                )
            )
            .scalars()
            .all()
        )
        audits = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.operation == "lifecycle_set")
                )
            )
            .scalars()
            .all()
        )
    assert len(events) == 1 and events[0].source_id == "operator"
    assert events[0].effective_at is None  # never fabricated
    assert events[0].details["reason"] == "confirmed by notice 2026-09-20"
    assert len(audits) == 1 and audits[0].metadata_["to"] == "DELISTED"


async def test_lifecycle_change_validates_and_a_repeat_is_a_noop(
    factory: Factory, tmp_path: Path
) -> None:
    await _import(factory, tmp_path, NASDAQ_LISTED_SOURCE_ID, _nasdaq(), 0)
    aapl = await _aapl(factory)
    delisted, unknown = LifecycleStatus.DELISTED, LifecycleStatus.UNKNOWN
    async with factory() as session:
        with pytest.raises(LifecycleError, match="reason"):
            await set_lifecycle(session, aapl.instrument_id, delisted, reason=" ", now=T0)
        with pytest.raises(LifecycleError, match="cannot be set"):
            await set_lifecycle(session, aapl.instrument_id, unknown, reason="x", now=T0)
        with pytest.raises(LifecycleError, match="unknown instrument"):
            await set_lifecycle(session, uuid.uuid4(), delisted, reason="x", now=T0)
        active = LifecycleStatus.ACTIVE
        same = await set_lifecycle(session, aapl.instrument_id, active, reason="x", now=T0)
        await session.commit()
    assert same is LifecycleStatus.ACTIVE
    async with factory() as session:
        query = (
            select(func.count())
            .select_from(InstrumentStatusEvent)
            .where(InstrumentStatusEvent.source_id == "operator")
        )
        assert (await session.execute(query)).scalar_one() == 0


async def test_a_delisted_instrument_is_not_reactivated_by_the_next_refresh(
    factory: Factory, tmp_path: Path
) -> None:
    await _import(factory, tmp_path, NASDAQ_LISTED_SOURCE_ID, _nasdaq(), 0)
    aapl = await _aapl(factory)
    async with factory() as session:
        await set_lifecycle(
            session, aapl.instrument_id, LifecycleStatus.DELISTED, reason="notice", now=T0
        )
        await session.commit()
    extra = ["ZZZZ|Zed Corp - Common Stock|Q|N|N|100|N|N"]
    await _import(factory, tmp_path, NASDAQ_LISTED_SOURCE_ID, _nasdaq(extra), 60 * 24)
    after = await _aapl(factory)
    assert after.lifecycle_status == "DELISTED"  # still listed upstream, yet stays DELISTED
