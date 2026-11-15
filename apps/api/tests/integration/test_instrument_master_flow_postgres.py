"""Refresh pipeline, build id and candidate approval against a real PostgreSQL."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.core.clock import FrozenClock
from trading_platform.db.models.user import User
from trading_platform.instruments import candidates
from trading_platform.instruments.build_id import current_build_id
from trading_platform.instruments.enums import CandidateStatus
from trading_platform.instruments.master_service import (
    rebuild_index,
    refresh_from_snapshot,
    status,
)
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentReconciliationCandidate,
    InstrumentRedirect,
    InstrumentSearchDocument,
)
from trading_platform.instruments.resolution import (
    ResolutionState,
    get_instrument_details,
    resolve_symbol,
)
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import NASDAQ_LISTED_SOURCE_ID
from trading_platform.watchlists.service import WatchlistService

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
_COLUMNS = ["Symbol", "Security Name", "Market Category", "Test Issue"]
_COLUMNS += ["Financial Status", "Round Lot Size", "ETF", "NextShares"]
HEADER = "|".join(_COLUMNS) + "\n"


def _file(rows: list[tuple[str, str]]) -> bytes:
    body = "".join(f"{s}|{n}|Q|N|N|100|N|N\n" for s, n in rows)
    return (HEADER + body + "File Creation Time: 0910202623:00|||||||\n").encode()


def _base(n: int = 30) -> list[tuple[str, str]]:
    return [(f"A{i:03d}", f"Company A{i} - Common Stock") for i in range(n)]


def _snap(rows: list[tuple[str, str]], at: datetime) -> RawSnapshot:
    return RawSnapshot(NASDAQ_LISTED_SOURCE_ID, "file:///x", _file(rows), at, "n.txt")


async def _refresh(factory: Factory, store: SnapshotStore, rows, at, **kw):  # type: ignore[no-untyped-def]
    return await refresh_from_snapshot(
        factory, store, NASDAQ_LISTED_SOURCE_ID, _snap(rows, at), now=at, **kw
    )


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_full_refresh_applies_reindexes_and_stamps_a_build_id(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    result = await _refresh(factory, store, _base(), T0)
    assert result.outcome == "STAGED" and result.applied
    assert result.plan and result.plan["creates"] == 30
    assert result.search_documents == 30
    assert result.build_id and result.build_id.startswith("imb_")
    assert await _count(factory, Instrument) == 30
    assert await _count(factory, InstrumentSearchDocument) == 30
    async with factory() as session:
        report = await status(session)
    assert report["instruments"] == 30 and report["build_id"] == result.build_id
    assert report["sources"]["nasdaq_listed"]["last_accepted"]["status"] == "RECONCILED"


async def test_dry_run_then_real_run_still_applies(factory: Factory, tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    dry = await _refresh(factory, store, _base(), T0, dry_run=True)
    assert not dry.applied and dry.plan and dry.plan["creates"] == 30
    assert await _count(factory, Instrument) == 0

    real = await _refresh(factory, store, _base(), T0 + timedelta(hours=1))
    assert real.outcome == "UNCHANGED" and real.applied  # staged earlier -> reconciled now
    assert await _count(factory, Instrument) == 30

    again = await _refresh(factory, store, _base(), T0 + timedelta(hours=2))
    assert not again.applied and "already imported and reconciled" in (again.note or "")


async def test_snapshot_only_stages_without_reconciling(factory: Factory, tmp_path: Path) -> None:
    result = await _refresh(factory, SnapshotStore(tmp_path), _base(), T0, snapshot_only=True)
    assert result.outcome == "STAGED" and not result.applied and result.plan is None
    assert await _count(factory, Instrument) == 0


async def test_rejected_snapshot_stops_the_pipeline(factory: Factory, tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    await _refresh(factory, store, _base(100), T0)
    truncated = await _refresh(factory, store, _base(50), T0 + timedelta(days=1))
    assert truncated.outcome == "REJECTED" and "RECORD_COUNT_DROP" in (truncated.anomalies or "")
    assert not truncated.applied and truncated.build_id is None
    assert await _count(factory, Instrument) == 100


async def test_build_id_is_reproducible_and_reacts_to_new_snapshots_and_decisions(
    factory: Factory, tmp_path: Path
) -> None:
    store = SnapshotStore(tmp_path)
    first = await _refresh(factory, store, _base(), T0)
    async with factory() as session:
        assert await current_build_id(session) == first.build_id
    _, rebuilt = await rebuild_index(factory, now=T0 + timedelta(minutes=5))
    assert rebuilt == first.build_id  # rebuilding the index changes nothing about the inputs

    rows = _base() + [("NEW001", "Fresh Corp - Common Stock")]
    second = await _refresh(factory, store, rows, T0 + timedelta(days=1))
    assert second.build_id and second.build_id != first.build_id


async def _symbol_change_setup(factory: Factory, tmp_path: Path):  # type: ignore[no-untyped-def]
    store = SnapshotStore(tmp_path)
    await _refresh(factory, store, _base() + [("OLDX", "Acme Holdings Inc. Common Stock")], T0)
    async with factory() as session:
        old = (
            await session.execute(select(Instrument).where(Instrument.display_symbol == "OLDX"))
        ).scalar_one()
        user = User(email="a@example.com", password_hash="x", updated_at=T0)
        session.add(user)
        await session.flush()
        service = WatchlistService(session, FrozenClock(T0))
        wl = await service.create(user.id, "Mine")
        await service.add_item(user.id, wl.watchlist_id, old.instrument_id)
        await session.commit()
        old_id, user_id, wl_id = old.instrument_id, user.id, wl.watchlist_id
    changed = _base() + [("NEWX", "Acme Holdings Inc. Common Stock")]
    await _refresh(factory, store, changed, T0 + timedelta(days=1))
    return old_id, user_id, wl_id


async def test_approving_a_symbol_change_keeps_the_survivor_uuid(
    factory: Factory, tmp_path: Path
) -> None:
    old_id, user_id, wl_id = await _symbol_change_setup(factory, tmp_path)
    async with factory() as session:
        pending = await candidates.list_candidates(session)
        assert len(pending) == 1 and pending[0].old_instrument_id == old_id
        new_id = (
            (await session.execute(select(Instrument).where(Instrument.display_symbol == "NEWX")))
            .scalar_one()
            .instrument_id
        )
        # the new listing is ALSO on someone's list: both must end up on the survivor once
        service = WatchlistService(session, FrozenClock(T0))
        other = await service.create(user_id, "Other")
        await service.add_item(user_id, other.watchlist_id, new_id)
        await service.add_item(user_id, wl_id, new_id)  # survivor already there: duplicate case
        await session.commit()
        candidate_id = pending[0].candidate_id

    now = T0 + timedelta(days=2)
    async with factory() as session:
        survivor = await candidates.approve(session, candidate_id, now=now)
        await session.commit()
    assert survivor == old_id
    await rebuild_index(factory, now=now)

    async with factory() as session:
        details = await get_instrument_details(session, old_id)
        assert details is not None
        assert (details.symbol, details.lifecycle_status) == ("NEWX", "ACTIVE")
        by_type = {a.alias_type: a for a in details.aliases}
        assert by_type["LISTING_SYMBOL"].value == "NEWX" and by_type["LISTING_SYMBOL"].is_primary
        assert by_type["FORMER_SYMBOL"].value == "OLDX" and by_type["FORMER_SYMBOL"].valid_to

        # the new ticker resolves to the SURVIVOR; the retired UUID redirects to it
        assert (await resolve_symbol(session, "NEWX")).instrument_id == old_id
        retired = await get_instrument_details(session, new_id)
        assert retired is not None and retired.instrument_id == old_id
        assert retired.redirected_from == new_id
        assert (await session.get(InstrumentRedirect, new_id)) is not None

        # watchlists: one entry per list on the survivor, nothing pointing at the retired row
        lists = await WatchlistService(session, FrozenClock(T0)).list_watchlists(user_id)
        assert {w.name: w.item_count for w in lists} == {"Mine": 1, "Other": 1}
        retired_row = await session.get(Instrument, new_id)
        assert retired_row is not None and retired_row.lifecycle_status == "INACTIVE"

        candidate = await session.get(InstrumentReconciliationCandidate, candidate_id)
        assert candidate is not None and candidate.status == CandidateStatus.ACCEPTED.value
        assert candidate.reviewed_at == now

        status_events = await get_instrument_details(session, old_id)
        assert (
            status_events is not None
            and "manual_reconciliation" in status_events.provenance_sources
        )

    async with factory() as session:  # a second review is refused
        with pytest.raises(candidates.CandidateError):
            await candidates.approve(session, candidate_id, now=now)
        with pytest.raises(candidates.CandidateError):
            await candidates.reject(session, candidate_id, now=now)


async def test_build_id_records_the_manual_decision(factory: Factory, tmp_path: Path) -> None:
    _, _, _ = await _symbol_change_setup(factory, tmp_path)
    async with factory() as session:
        before = await current_build_id(session)
        pending = await candidates.list_candidates(session)
        await candidates.reject(session, pending[0].candidate_id, now=T0 + timedelta(days=2))
        await session.commit()
    async with factory() as session:
        after = await current_build_id(session)
    assert after != before  # a manual decision is an input to the build


async def test_rejecting_leaves_both_instruments_untouched(
    factory: Factory, tmp_path: Path
) -> None:
    _, _, _ = await _symbol_change_setup(factory, tmp_path)
    async with factory() as session:
        pending = await candidates.list_candidates(session)
        await candidates.reject(session, pending[0].candidate_id, now=T0 + timedelta(days=2))
        await session.commit()
        assert await candidates.list_candidates(session) == []
        assert len(await candidates.list_candidates(session, None)) == 1
    assert await _count(factory, Instrument) == 32  # OLDX + NEWX both still exist
    assert await _count(factory, InstrumentRedirect) == 0


async def test_unknown_or_unreconciled_candidates_are_refused(factory: Factory) -> None:
    async with factory() as session:
        with pytest.raises(candidates.CandidateError):
            await candidates.approve(session, uuid.uuid4(), now=T0)


async def test_alias_rows_survive_the_swap(factory: Factory, tmp_path: Path) -> None:
    old_id, _, _ = await _symbol_change_setup(factory, tmp_path)
    async with factory() as session:
        candidate_id = (await candidates.list_candidates(session))[0].candidate_id
        await candidates.approve(session, candidate_id, now=T0 + timedelta(days=2))
        await session.commit()
        aliases = (
            (
                await session.execute(
                    select(InstrumentAlias).where(InstrumentAlias.instrument_id == old_id)
                )
            )
            .scalars()
            .all()
        )
    assert sorted(a.alias_value for a in aliases) == ["NEWX", "OLDX"]
    assert resolve_symbol is not None and ResolutionState.RESOLVED.value == "RESOLVED"
