"""SEC issuer/CIK enrichment through the real pipeline (M3 tests 013-014)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments.fx_pairs import ensure_fx_pairs
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import (
    Instrument,
    Issuer,
    IssuerIdentifier,
    IssuerInstrumentLink,
    SourceSnapshot,
)
from trading_platform.instruments.resolution import get_instrument_details
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import (
    NASDAQ_LISTED_SOURCE_ID,
    NASDAQ_OTHER_LISTED_SOURCE_ID,
    SEC_SOURCE_ID,
)

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
_LISTED = ["Symbol", "Security Name", "Market Category", "Test Issue"]
_LISTED += ["Financial Status", "Round Lot Size", "ETF", "NextShares"]
_OTHER = ["ACT Symbol", "Security Name", "Exchange", "CQS Symbol"]
_OTHER += ["ETF", "Round Lot Size", "Test Issue", "NASDAQ Symbol"]
FOOT = "File Creation Time: 0910202623:00|||||||\n"


def _nasdaq() -> bytes:
    rows = [("AAPL", "Apple Inc. - Common Stock"), ("MSFT", "Microsoft Corp - Common Stock")]
    rows += [(f"A{i:03d}", f"Company A{i} - Common Stock") for i in range(30)]
    body = "".join(f"{s}|{n}|Q|N|N|100|N|N\n" for s, n in rows)
    return ("|".join(_LISTED) + "\n" + body + FOOT).encode()


def _other() -> bytes:
    rows = [
        ("BRK.A", "Berkshire Hathaway Class A Common Stock", "N"),
        ("BRK.B", "Berkshire Hathaway Class B Common Stock", "N"),
        ("DUP", "Dup NYSE Common Stock", "N"),
    ] + [(f"B{i:03d}", f"Company B{i} Common Stock", "N") for i in range(30)]
    body = "".join(f"{s}|{n}|{x}|{s}|N|100|N|{s}\n" for s, n, x in rows)
    return ("|".join(_OTHER) + "\n" + body + FOOT).encode()


def _sec(rows: list[list[object]]) -> bytes:
    return json.dumps({"fields": ["cik", "name", "ticker", "exchange"], "data": rows}).encode()


async def _import(factory: Factory, tmp_path: Path, source: str, data: bytes, day: int = 0):  # type: ignore[no-untyped-def]
    at = T0 + timedelta(days=day)
    snap = RawSnapshot(source, "file:///x", data, at, "x.dat")
    return await refresh_from_snapshot(factory, SnapshotStore(tmp_path), source, snap, now=at)


async def _seed(factory: Factory, tmp_path: Path) -> None:
    await _import(factory, tmp_path, NASDAQ_LISTED_SOURCE_ID, _nasdaq())
    await _import(factory, tmp_path, NASDAQ_OTHER_LISTED_SOURCE_ID, _other())


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


SEC_ROWS: list[list[object]] = [
    [320193, "Apple Inc.", "AAPL", "Nasdaq"],
    [789019, "MICROSOFT CORP", "MSFT", "Nasdaq"],
    [1067983, "BERKSHIRE HATHAWAY INC", "BRK-A", "NYSE"],
    [1067983, "BERKSHIRE HATHAWAY INC", "BRK-B", "NYSE"],
    [999, "Not Listed Here Inc", "NOPE", "Nasdaq"],  # no instrument: must not drop anything
]


async def test_sec_snapshot_attaches_issuers_and_ciks_to_existing_instruments(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed(factory, tmp_path)
    before = await _count(factory, Instrument)
    result = await _import(factory, tmp_path, SEC_SOURCE_ID, _sec(SEC_ROWS), 1)
    assert result.applied and result.plan is not None
    assert result.plan["new_issuers"] == 3 and result.plan["links"] == 4
    assert result.plan["unmatched"] == 1

    assert await _count(factory, Instrument) == before  # the SEC file never creates instruments
    assert await _count(factory, Issuer) == 3
    async with factory() as session:
        ciks = {
            i.id_value for i in (await session.execute(select(IssuerIdentifier))).scalars().all()
        }
        assert ciks == {"0000320193", "0000789019", "0001067983"}  # 10-digit CIKs
        # BRK.A and BRK.B: ONE issuer, TWO instruments (test 013)
        links = (await session.execute(select(IssuerInstrumentLink))).scalars().all()
        by_issuer: dict[object, int] = {}
        for link in links:
            by_issuer[link.issuer_id] = by_issuer.get(link.issuer_id, 0) + 1
        assert sorted(by_issuer.values()) == [1, 1, 2]
        snapshot = (
            await session.execute(
                select(SourceSnapshot).where(SourceSnapshot.source_id == SEC_SOURCE_ID)
            )
        ).scalar_one()
        assert snapshot.ingest_status == "RECONCILED"


async def test_details_show_the_issuer_and_cik(factory: Factory, tmp_path: Path) -> None:
    await _seed(factory, tmp_path)
    await _import(factory, tmp_path, SEC_SOURCE_ID, _sec(SEC_ROWS), 1)
    async with factory() as session:
        aapl = (
            await session.execute(select(Instrument).where(Instrument.display_symbol == "AAPL"))
        ).scalar_one()
        details = await get_instrument_details(session, aapl.instrument_id)
    assert details is not None
    assert [(i.legal_name, [x.value for x in i.identifiers]) for i in details.issuers] == [
        ("Apple Inc.", ["0000320193"])
    ]


async def test_listings_without_a_sec_mapping_are_kept_valid(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed(factory, tmp_path)
    await _import(factory, tmp_path, SEC_SOURCE_ID, _sec(SEC_ROWS[:1]), 1)
    async with factory() as session:
        no_cik = (
            await session.execute(select(Instrument).where(Instrument.display_symbol == "A000"))
        ).scalar_one()
    assert no_cik.lifecycle_status == "ACTIVE"  # test 014


async def test_reimport_is_idempotent_and_a_changed_file_adds_only_the_difference(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed(factory, tmp_path)
    await _import(factory, tmp_path, SEC_SOURCE_ID, _sec(SEC_ROWS[:3]), 1)
    same = await _import(factory, tmp_path, SEC_SOURCE_ID, _sec(SEC_ROWS[:3]), 2)
    assert not same.applied and "already imported" in (same.note or "")

    more = await _import(factory, tmp_path, SEC_SOURCE_ID, _sec(SEC_ROWS[:4]), 3)
    assert more.plan is not None
    assert more.plan["new_issuers"] == 0  # Berkshire's issuer already exists
    assert more.plan["links"] == 1  # only BRK-B is new
    assert more.plan["already_linked"] == 3
    assert await _count(factory, Issuer) == 3


async def test_a_shared_ticker_without_venue_context_is_reported_ambiguous(
    factory: Factory, tmp_path: Path
) -> None:
    # DUP exists once (NYSE); make a second DUP on Nasdaq so the bare ticker is ambiguous
    nasdaq = _nasdaq().replace(b"AAPL|", b"DUP|Dup Nasdaq Common Stock|Q|N|N|100|N|N\nAAPL|", 1)
    await _import(factory, tmp_path, NASDAQ_LISTED_SOURCE_ID, nasdaq)
    await _import(factory, tmp_path, NASDAQ_OTHER_LISTED_SOURCE_ID, _other())
    result = await _import(
        factory, tmp_path, SEC_SOURCE_ID, _sec([[555, "Dup Co", "DUP", None], *SEC_ROWS[:1]]), 1
    )
    assert result.plan is not None and result.plan["ambiguous"] == 1
    assert any("SEC_TICKER_AMBIGUOUS" in w for w in result.plan_warnings)
    async with factory() as session:
        ciks = {
            i.id_value for i in (await session.execute(select(IssuerIdentifier))).scalars().all()
        }
    assert "0000000555" not in ciks  # never guessed


async def test_dry_run_writes_nothing_then_a_real_run_applies(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed(factory, tmp_path)
    at = T0 + timedelta(days=1)
    snap = RawSnapshot(SEC_SOURCE_ID, "file:///s", _sec(SEC_ROWS), at, "s.json")
    dry = await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), SEC_SOURCE_ID, snap, now=at, dry_run=True
    )
    assert not dry.applied and dry.plan and dry.plan["links"] == 4
    assert await _count(factory, Issuer) == 0

    real = await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), SEC_SOURCE_ID, snap, now=at + timedelta(hours=1)
    )
    assert real.applied and await _count(factory, Issuer) == 3


async def test_a_currency_pair_in_the_database_does_not_stop_the_sec_list(
    factory: Factory, tmp_path: Path
) -> None:
    async with factory() as session, session.begin():
        assert await ensure_fx_pairs(session, now=T0) > 0  # they have no venue
    await _seed(factory, tmp_path)
    result = await _import(factory, tmp_path, SEC_SOURCE_ID, _sec(SEC_ROWS), 1)
    assert result.applied
    assert await _count(factory, IssuerInstrumentLink) == 4
