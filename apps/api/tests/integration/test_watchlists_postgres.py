"""Watchlist service against a real PostgreSQL: scoping (IDOR), versioning, idempotency,
archive semantics, ordering, and concurrency (M3.12)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.core.clock import FrozenClock
from trading_platform.db.models.user import User
from trading_platform.instruments.models import Instrument
from trading_platform.watchlists.models import Watchlist, WatchlistItem
from trading_platform.watchlists.service import (
    InstrumentNotFoundError,
    InvalidWatchlistNameError,
    ReorderMismatchError,
    WatchlistNameConflictError,
    WatchlistNotFoundError,
    WatchlistService,
    WatchlistVersionConflictError,
)

NOW = datetime(2026, 9, 21, 9, 0, tzinfo=UTC)


async def _user(factory: Factory, email: str) -> uuid.UUID:
    async with factory() as session:
        user = User(email=email, password_hash="x", updated_at=NOW)
        session.add(user)
        await session.commit()
        return user.id


async def _instruments(factory: Factory, count: int) -> list[uuid.UUID]:
    async with factory() as session:
        rows = [
            Instrument(
                instrument_type="EQUITY_COMMON",
                display_symbol=f"S{i:02d}",
                display_name=f"Company {i}",
                lifecycle_status="ACTIVE",
                classification_source="test",
                classification_confidence=1,
            )
            for i in range(count)
        ]
        session.add_all(rows)
        await session.commit()
        return [r.instrument_id for r in rows]


def _service(session) -> WatchlistService:  # type: ignore[no-untyped-def]
    return WatchlistService(session, FrozenClock(NOW))


async def test_create_list_rename_archive_lifecycle(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        service = _service(session)
        us = await service.create(owner, "  US Market ")
        forex = await service.create(owner, "Forex")
        await session.commit()
        assert us.name == "US Market" and us.version == 1
        assert forex.sort_order > us.sort_order
        assert [w.name for w in await service.list_watchlists(owner)] == ["US Market", "Forex"]

        renamed = await service.rename(owner, us.watchlist_id, "Very Important \U0001f680", 1)
        await session.commit()
        assert renamed.version == 2

        await service.archive(owner, forex.watchlist_id)
        await session.commit()
        assert [w.name for w in await service.list_watchlists(owner)] == [
            "Very Important \U0001f680"
        ]
        # archived rows are kept, not destroyed
        total = (await session.execute(select(func.count()).select_from(Watchlist))).scalar_one()
        assert total == 2


async def test_active_names_are_unique_but_archiving_frees_the_name(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    other = await _user(factory, "b@example.com")
    async with factory() as session:
        service = _service(session)
        first = await service.create(owner, "Forex")
        await session.commit()
        with pytest.raises(WatchlistNameConflictError):
            await service.create(owner, "  forex ")
        await session.rollback()

        assert (await service.create(other, "Forex")).name == "Forex"  # per-user uniqueness
        await session.commit()

        await service.archive(owner, first.watchlist_id)
        await session.commit()
        assert (await service.create(owner, "Forex")).version == 1
        await session.commit()


async def test_invalid_names_never_reach_the_database(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        service = _service(session)
        for bad in ("", "  ", "x" * 101, "a\x00b"):
            with pytest.raises(InvalidWatchlistNameError):
                await service.create(owner, bad)
        assert (await service.list_watchlists(owner)) == []


async def test_other_users_lists_are_invisible_and_immutable(factory: Factory) -> None:
    """IDOR (M3.12.10): user A cannot read, rename, archive or add to user B's list."""

    alice = await _user(factory, "a@example.com")
    bob = await _user(factory, "b@example.com")
    instrument = (await _instruments(factory, 1))[0]
    async with factory() as session:
        service = _service(session)
        bobs = await service.create(bob, "Bob private")
        await service.add_item(bob, bobs.watchlist_id, instrument)
        await session.commit()
        bobs_id = bobs.watchlist_id

        assert await service.list_watchlists(alice) == []
        with pytest.raises(WatchlistNotFoundError):
            await service.get(alice, bobs_id)
        with pytest.raises(WatchlistNotFoundError):
            await service.rename(alice, bobs_id, "Hacked", 2)
        with pytest.raises(WatchlistNotFoundError):
            await service.archive(alice, bobs_id)
        with pytest.raises(WatchlistNotFoundError):
            await service.add_item(alice, bobs_id, instrument)
        with pytest.raises(WatchlistNotFoundError):
            await service.remove_item(alice, bobs_id, instrument)
        with pytest.raises(WatchlistNotFoundError):
            await service.reorder_items(alice, bobs_id, [instrument], 2)
        await session.rollback()

        untouched = await service.get(bob, bobs_id)
        assert untouched.name == "Bob private"
        assert untouched.version == 2
        assert [i.instrument_id for i in untouched.items] == [instrument]
        # a missing list and someone else's list are indistinguishable
        with pytest.raises(WatchlistNotFoundError):
            await service.get(alice, uuid.uuid4())


async def test_add_is_idempotent_and_prevents_duplicates(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    ids = await _instruments(factory, 2)
    async with factory() as session:
        service = _service(session)
        wl = await service.create(owner, "List")
        first = await service.add_item(owner, wl.watchlist_id, ids[0], note="watch closely")
        again = await service.add_item(owner, wl.watchlist_id, ids[0])
        await session.commit()
        assert not first.already_present and again.already_present
        assert again.item.watchlist_item_id == first.item.watchlist_item_id
        assert again.version == first.version  # the no-op did not bump the version

        # the same instrument may live in several lists
        other = await service.create(owner, "Other")
        assert not (await service.add_item(owner, other.watchlist_id, ids[0])).already_present
        await session.commit()

        with pytest.raises(InstrumentNotFoundError):
            await service.add_item(owner, wl.watchlist_id, uuid.uuid4())
        count = (
            await session.execute(
                select(func.count())
                .select_from(WatchlistItem)
                .where(WatchlistItem.watchlist_id == wl.watchlist_id)
            )
        ).scalar_one()
        assert count == 1


async def test_versions_increment_on_every_mutation_and_stale_writes_conflict(
    factory: Factory,
) -> None:
    owner = await _user(factory, "a@example.com")
    ids = await _instruments(factory, 3)
    async with factory() as session:
        service = _service(session)
        wl = await service.create(owner, "List")  # v1
        await service.add_item(owner, wl.watchlist_id, ids[0])  # v2
        await service.add_item(owner, wl.watchlist_id, ids[1])  # v3
        await service.remove_item(owner, wl.watchlist_id, ids[1])  # v4
        await service.set_note(owner, wl.watchlist_id, ids[0], "n")  # v5
        assert (await service.get(owner, wl.watchlist_id)).version == 5

        with pytest.raises(WatchlistVersionConflictError) as conflict:
            await service.rename(owner, wl.watchlist_id, "New", expected_version=1)
        assert conflict.value.current_version == 5
        with pytest.raises(WatchlistVersionConflictError):
            await service.reorder_items(owner, wl.watchlist_id, [ids[0]], expected_version=4)
        assert (await service.rename(owner, wl.watchlist_id, "New", 5)).version == 6


async def test_item_order_insert_between_and_reorder(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    ids = await _instruments(factory, 5)
    async with factory() as session:
        service = _service(session)
        wl = await service.create(owner, "List")
        for instrument in ids[:3]:
            await service.add_item(owner, wl.watchlist_id, instrument)
        view = await service.get(owner, wl.watchlist_id)
        assert [i.sort_order for i in view.items] == [1024, 2048, 3072]

        # insert the fourth right after the first
        await service.add_item(owner, wl.watchlist_id, ids[3], after_instrument_id=ids[0])
        view = await service.get(owner, wl.watchlist_id)
        assert [i.instrument_id for i in view.items] == [ids[0], ids[3], ids[1], ids[2]]
        assert view.items[1].sort_order == 1536

        reordered = await service.reorder_items(
            owner, wl.watchlist_id, [ids[2], ids[1], ids[3], ids[0]], view.version
        )
        assert [i.instrument_id for i in reordered.items] == [ids[2], ids[1], ids[3], ids[0]]
        assert [i.sort_order for i in reordered.items] == [1024, 2048, 3072, 4096]

        with pytest.raises(ReorderMismatchError):
            await service.reorder_items(owner, wl.watchlist_id, ids[:2], reordered.version)
        with pytest.raises(ReorderMismatchError):
            await service.reorder_items(
                owner, wl.watchlist_id, [ids[0], ids[0], ids[1], ids[2]], reordered.version
            )
        with pytest.raises(ReorderMismatchError):
            await service.add_item(owner, wl.watchlist_id, ids[4], after_instrument_id=uuid.uuid4())


async def test_exhausted_gap_renumbers_transactionally(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    ids = await _instruments(factory, 16)
    async with factory() as session:
        service = _service(session)
        wl = await service.create(owner, "List")
        await service.add_item(owner, wl.watchlist_id, ids[0])
        await service.add_item(owner, wl.watchlist_id, ids[1])
        # keep inserting right after the first row: the gap halves until it is exhausted
        for instrument in ids[2:]:
            await service.add_item(owner, wl.watchlist_id, instrument, after_instrument_id=ids[0])
        view = await service.get(owner, wl.watchlist_id)
        orders = [i.sort_order for i in view.items]
        assert len(orders) == 16
        assert orders == sorted(set(orders))  # strictly increasing, no duplicates
        assert view.items[0].instrument_id == ids[0]
        assert [i.instrument_id for i in view.items][1] == ids[15]  # newest sits right after ids[0]


async def test_reorder_watchlists(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        service = _service(session)
        a = await service.create(owner, "A")
        b = await service.create(owner, "B")
        c = await service.create(owner, "C")
        views = await service.reorder_watchlists(
            owner, [c.watchlist_id, a.watchlist_id, b.watchlist_id]
        )
        assert [v.name for v in views] == ["C", "A", "B"]
        with pytest.raises(ReorderMismatchError):
            await service.reorder_watchlists(owner, [a.watchlist_id])


async def test_archiving_a_list_keeps_instruments_and_other_lists(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    ids = await _instruments(factory, 1)
    async with factory() as session:
        service = _service(session)
        one = await service.create(owner, "One")
        two = await service.create(owner, "Two")
        await service.add_item(owner, one.watchlist_id, ids[0])
        await service.add_item(owner, two.watchlist_id, ids[0])
        await service.archive(owner, one.watchlist_id)
        await session.commit()
        assert (await service.get(owner, two.watchlist_id)).item_count == 1
        assert await session.get(Instrument, ids[0]) is not None
        # the archived list's items are retained for a later restore
        kept = (
            await session.execute(
                select(func.count())
                .select_from(WatchlistItem)
                .where(WatchlistItem.watchlist_id == one.watchlist_id)
            )
        ).scalar_one()
        assert kept == 1


async def test_concurrent_adds_of_the_same_instrument_yield_one_row(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    instrument = (await _instruments(factory, 1))[0]
    async with factory() as session:
        wl = await _service(session).create(owner, "List")
        await session.commit()

    async def add() -> bool:
        async with factory() as session:
            result = await _service(session).add_item(owner, wl.watchlist_id, instrument)
            await session.commit()
            return result.already_present

    outcomes = await asyncio.gather(*(add() for _ in range(6)))
    assert outcomes.count(False) == 1  # exactly one real insert; the rest were no-ops
    async with factory() as session:
        view = await _service(session).get(owner, wl.watchlist_id)
    assert view.item_count == 1
    assert view.version == 2  # one real mutation after creation


async def test_inactive_instruments_stay_in_the_list_with_their_status(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    instrument = (await _instruments(factory, 1))[0]
    async with factory() as session:
        service = _service(session)
        wl = await service.create(owner, "List")
        await service.add_item(owner, wl.watchlist_id, instrument)
        await session.commit()
        row = await session.get(Instrument, instrument)
        assert row is not None
        row.lifecycle_status = "DELISTED"
        row.display_symbol = "NEWSYM"
        await session.commit()
        item = (await service.get(owner, wl.watchlist_id)).items[0]
        assert item.lifecycle_status == "DELISTED"  # shown with a lifecycle warning, not removed
        assert item.symbol == "NEWSYM"  # follows canonical identity; no list migration needed


async def test_archived_lists_can_be_restored_whole(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    other = await _user(factory, "b@example.com")
    ids = await _instruments(factory, 2)
    async with factory() as session:
        service = _service(session)
        wl = await service.create(owner, "Research")
        await service.add_item(owner, wl.watchlist_id, ids[0])
        await service.add_item(owner, wl.watchlist_id, ids[1])
        await service.archive(owner, wl.watchlist_id)
        await session.commit()

        assert await service.list_watchlists(owner) == []
        archived = await service.list_archived(owner)
        assert [(a.name, a.item_count) for a in archived] == [("Research", 2)]
        assert await service.list_archived(other) == []  # never another user's archive

        restored = await service.restore(owner, wl.watchlist_id)
        await session.commit()
        assert restored.item_count == 2  # its items were kept
        assert [w.name for w in await service.list_watchlists(owner)] == ["Research"]
        assert await service.list_archived(owner) == []
        with pytest.raises(WatchlistNotFoundError):
            await service.restore(owner, wl.watchlist_id)  # already active
        with pytest.raises(WatchlistNotFoundError):
            await service.restore(other, wl.watchlist_id)


async def test_restore_refuses_a_name_now_used_by_an_active_list(factory: Factory) -> None:
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        service = _service(session)
        old = await service.create(owner, "Forex")
        await service.archive(owner, old.watchlist_id)
        await service.create(owner, "Forex")  # the freed name is reused
        await session.commit()
        with pytest.raises(WatchlistNameConflictError):
            await service.restore(owner, old.watchlist_id)
        await session.rollback()
        assert [w.name for w in await service.list_archived(owner)] == ["Forex"]


async def test_renaming_to_a_taken_name_is_a_clean_conflict_and_the_session_survives(
    factory: Factory,
) -> None:
    """Regression: the rename mutated the row BEFORE opening the SAVEPOINT, so the unique
    violation surfaced in the outer transaction and poisoned the session (a 500 over HTTP)."""

    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        service = _service(session)
        first = await service.create(owner, "Alpha")
        second = await service.create(owner, "Beta")
        await session.commit()
        with pytest.raises(WatchlistNameConflictError):
            await service.rename(owner, second.watchlist_id, "  ALPHA ", second.version)
        # no rollback needed: the same session keeps working, and nothing was changed
        views = {v.name: v for v in await service.list_watchlists(owner)}
        assert set(views) == {"Alpha", "Beta"}
        assert views["Beta"].version == second.version
        assert (
            await service.rename(owner, first.watchlist_id, "Alpha 2", first.version)
        ).name == "Alpha 2"
