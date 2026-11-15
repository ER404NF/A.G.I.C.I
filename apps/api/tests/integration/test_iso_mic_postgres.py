"""ISO MIC registry through the real pipeline (M3 tests 001-002)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import Instrument, SourceSnapshot, Venue
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import (
    ISO_MIC_SOURCE_ID,
    NASDAQ_LISTED_SOURCE_ID,
)

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
HEADER = (
    "ISO COUNTRY CODE (ISO 3166),MIC,OPERATING MIC,OPRT/SGMT,"
    "MARKET NAME-INSTITUTION DESCRIPTION,LEGAL ENTITY NAME,ACRONYM,CITY,STATUS"
)
FILLER = [f"US,X{i:03d},X{i:03d},OPRT,FILLER MARKET {i},,,,ACTIVE" for i in range(30)]


def _registry(*rows: str) -> bytes:
    return ("\n".join([HEADER, *rows, *FILLER]) + "\n").encode()


XNAS = "US,XNAS,XNAS,OPRT,NASDAQ STOCK MARKET,NASDAQ INC,NASDAQ,NEW YORK,ACTIVE"
XIST = "TR,XIST,XIST,OPRT,BORSA ISTANBUL,BORSA ISTANBUL AS,BIST,ISTANBUL,ACTIVE"

_LISTED = (
    "Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares"
)
_ROWS = "".join(f"A{i:03d}|Company {i} - Common Stock|Q|N|N|100|N|N\n" for i in range(30))


async def _iso(factory: Factory, tmp_path: Path, data: bytes, day: int = 0):  # type: ignore[no-untyped-def]
    at = T0 + timedelta(days=day)
    snap = RawSnapshot(ISO_MIC_SOURCE_ID, "file:///m", data, at, "iso.csv")
    return await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), ISO_MIC_SOURCE_ID, snap, now=at
    )


async def _venues(factory: Factory) -> dict[str, Venue]:
    async with factory() as session:
        return {str(v.mic): v for v in (await session.execute(select(Venue))).scalars().all()}


async def test_registry_creates_venues_with_own_ids_and_no_instruments(
    factory: Factory, tmp_path: Path
) -> None:
    result = await _iso(factory, tmp_path, _registry(XNAS, XIST))
    assert result.applied and result.plan is not None and result.plan["created"] == 32
    venues = await _venues(factory)
    assert venues["XIST"].name == "BORSA ISTANBUL" and venues["XIST"].country_code == "TR"
    assert venues["XIST"].acronym == "BIST" and venues["XIST"].source_id == "iso_mic"
    assert venues["XIST"].venue_id != venues["XNAS"].venue_id  # own UUID, MIC is an attribute
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() == 0


async def test_registry_enriches_a_venue_the_directories_created_without_changing_its_id(
    factory: Factory, tmp_path: Path
) -> None:
    at = T0
    listed = (
        "|".join(_LISTED.split("|")) + "\n" + _ROWS + "File Creation Time: 0910202623:00|||||||\n"
    ).encode()
    await refresh_from_snapshot(
        factory,
        SnapshotStore(tmp_path),
        NASDAQ_LISTED_SOURCE_ID,
        RawSnapshot(NASDAQ_LISTED_SOURCE_ID, "file:///n", listed, at, "n.txt"),
        now=at,
    )
    before = (await _venues(factory))["XNAS"]
    assert before.source_id != "iso_mic"

    result = await _iso(factory, tmp_path, _registry(XNAS), 1)
    assert result.plan is not None and result.plan["created"] == 30 and result.plan["updated"] == 1
    after = (await _venues(factory))["XNAS"]
    assert after.venue_id == before.venue_id
    assert after.legal_entity_name == "NASDAQ INC" and after.source_id == "iso_mic"


async def test_reimport_is_idempotent_and_expiry_deactivates_without_deleting(
    factory: Factory, tmp_path: Path
) -> None:
    await _iso(factory, tmp_path, _registry(XNAS, XIST))
    same = await _iso(factory, tmp_path, _registry(XNAS, XIST), 1)
    assert not same.applied and "already imported" in (same.note or "")

    expired = XIST.replace("ACTIVE", "EXPIRED")
    changed = await _iso(factory, tmp_path, _registry(XNAS, expired), 2)
    assert changed.plan is not None and changed.plan["updated"] == 1
    venues = await _venues(factory)
    assert venues["XIST"].lifecycle_status == "INACTIVE"  # kept, not deleted


async def test_a_bad_header_is_rejected_and_writes_no_venues(
    factory: Factory, tmp_path: Path
) -> None:
    result = await _iso(factory, tmp_path, b"MIC,NAME\nXNAS,Nasdaq\n")
    assert result.outcome == "REJECTED"
    assert await _venues(factory) == {}
    async with factory() as session:
        snapshot = (await session.execute(select(SourceSnapshot))).scalar_one()
    assert snapshot.ingest_status == "REJECTED"


async def test_dry_run_writes_nothing(factory: Factory, tmp_path: Path) -> None:
    at = T0
    snap = RawSnapshot(ISO_MIC_SOURCE_ID, "file:///m", _registry(XNAS), at, "iso.csv")
    dry = await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), ISO_MIC_SOURCE_ID, snap, now=at, dry_run=True
    )
    assert not dry.applied and dry.plan and dry.plan["created"] == 31
    assert await _venues(factory) == {}
