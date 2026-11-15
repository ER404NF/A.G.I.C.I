"""Watchlist service (M3.12).

Every query is scoped by ``owner_user_id`` — UUID secrecy is not authorization
(M3.12.10). A list that belongs to someone else is indistinguishable from a list that
does not exist (``WatchlistNotFoundError`` either way), so nothing is disclosed and
nothing is mutated.

Mutating operations lock the list row (``FOR UPDATE``) so concurrent writers serialize,
and every successful content/order change bumps ``version`` and ``updated_at`` in the
same transaction (M3.12.5). Rename/reorder require ``expected_version`` and raise
``WatchlistVersionConflictError`` when stale.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.clock import Clock
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.watchlists import ordering
from trading_platform.watchlists.models import Watchlist, WatchlistItem

MAX_NAME_CHARS = 100
_WHITESPACE = re.compile(r"\s+")


class WatchlistError(Exception):
    """Base class for domain errors (mapped to API errors at the edge)."""


class WatchlistNotFoundError(WatchlistError):
    pass


class WatchlistVersionConflictError(WatchlistError):
    def __init__(self, current_version: int) -> None:
        super().__init__("watchlist changed since it was read")
        self.current_version = current_version


class WatchlistNameConflictError(WatchlistError):
    pass


class InvalidWatchlistNameError(WatchlistError):
    pass


class InstrumentNotFoundError(WatchlistError):
    pass


class ReorderMismatchError(WatchlistError):
    pass


def clean_name(raw: str) -> str:
    """Trim; 1-100 Unicode characters; no control characters; emoji preserved."""

    name = raw.strip()
    if not name:
        raise InvalidWatchlistNameError("name must not be empty")
    if len(name) > MAX_NAME_CHARS:
        raise InvalidWatchlistNameError(f"name must be at most {MAX_NAME_CHARS} characters")
    if any(unicodedata.category(ch).startswith("C") and ch != "\u200d" for ch in name):
        # Cc/Cf/Cs/Co/Cn rejected, except ZWJ which emoji sequences legitimately use
        raise InvalidWatchlistNameError("name must not contain control characters")
    return name


def normalize_name(name: str) -> str:
    """Uniqueness key: NFKC + casefold + collapsed internal whitespace."""

    return _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", name)).strip().casefold()


@dataclass(frozen=True)
class ItemView:
    watchlist_item_id: uuid.UUID
    instrument_id: uuid.UUID
    sort_order: int
    note: str | None
    added_at: datetime
    symbol: str
    name: str
    instrument_type: str
    lifecycle_status: str
    market_mic: str | None


@dataclass(frozen=True)
class WatchlistView:
    watchlist_id: uuid.UUID
    name: str
    sort_order: int
    version: int
    item_count: int
    created_at: datetime
    updated_at: datetime
    items: tuple[ItemView, ...] = ()


@dataclass(frozen=True)
class AddResult:
    item: WatchlistItem
    already_present: bool
    version: int


class WatchlistService:
    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._clock = clock

    # -- lists -----------------------------------------------------------------------
    async def list_watchlists(self, owner_id: uuid.UUID) -> list[WatchlistView]:
        counts = dict(
            (
                await self._session.execute(
                    select(WatchlistItem.watchlist_id, func.count())
                    .join(Watchlist, Watchlist.watchlist_id == WatchlistItem.watchlist_id)
                    .where(Watchlist.owner_user_id == owner_id)
                    .group_by(WatchlistItem.watchlist_id)
                )
            )
            .tuples()
            .all()
        )
        rows = (
            (
                await self._session.execute(
                    select(Watchlist)
                    .where(Watchlist.owner_user_id == owner_id, Watchlist.archived_at.is_(None))
                    .order_by(Watchlist.sort_order, Watchlist.watchlist_id)
                )
            )
            .scalars()
            .all()
        )
        return [_view(w, counts.get(w.watchlist_id, 0)) for w in rows]

    async def create(self, owner_id: uuid.UUID, raw_name: str) -> WatchlistView:
        name = clean_name(raw_name)
        last = (
            await self._session.execute(
                select(func.max(Watchlist.sort_order)).where(Watchlist.owner_user_id == owner_id)
            )
        ).scalar_one_or_none()
        now = self._clock.now()
        watchlist = Watchlist(
            owner_user_id=owner_id,
            name=name,
            normalized_name=normalize_name(name),
            sort_order=ordering.append_position(last),
            version=1,
            created_at=now,
            updated_at=now,
        )
        await self._flush_unique(watchlist)
        return _view(watchlist, 0)

    async def find_active_by_name(self, owner_id: uuid.UUID, raw_name: str) -> WatchlistView | None:
        """The owner's ACTIVE list whose normalized name matches (used by import to merge)."""

        watchlist = (
            await self._session.execute(
                select(Watchlist).where(
                    Watchlist.owner_user_id == owner_id,
                    Watchlist.normalized_name == normalize_name(clean_name(raw_name)),
                    Watchlist.archived_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        return (
            None
            if watchlist is None
            else _view(watchlist, await self._count(watchlist.watchlist_id))
        )

    async def get(self, owner_id: uuid.UUID, watchlist_id: uuid.UUID) -> WatchlistView:
        watchlist = await self._owned(owner_id, watchlist_id)
        items = await self._items(watchlist_id)
        return _view(watchlist, len(items), items)

    async def rename(
        self, owner_id: uuid.UUID, watchlist_id: uuid.UUID, raw_name: str, expected_version: int
    ) -> WatchlistView:
        name = clean_name(raw_name)
        watchlist = await self._owned(owner_id, watchlist_id, lock=True)
        self._check_version(watchlist, expected_version)

        def apply() -> None:
            watchlist.name = name
            watchlist.normalized_name = normalize_name(name)
            self._touch(watchlist)

        await self._flush_unique(watchlist, apply)
        return _view(watchlist, await self._count(watchlist_id))

    async def list_archived(self, owner_id: uuid.UUID) -> list[WatchlistView]:
        counts = dict(
            (
                await self._session.execute(
                    select(WatchlistItem.watchlist_id, func.count())
                    .join(Watchlist, Watchlist.watchlist_id == WatchlistItem.watchlist_id)
                    .where(Watchlist.owner_user_id == owner_id)
                    .group_by(WatchlistItem.watchlist_id)
                )
            )
            .tuples()
            .all()
        )
        rows = (
            (
                await self._session.execute(
                    select(Watchlist)
                    .where(Watchlist.owner_user_id == owner_id, Watchlist.archived_at.is_not(None))
                    .order_by(Watchlist.archived_at.desc(), Watchlist.watchlist_id)
                )
            )
            .scalars()
            .all()
        )
        return [_view(w, counts.get(w.watchlist_id, 0)) for w in rows]

    async def restore(self, owner_id: uuid.UUID, watchlist_id: uuid.UUID) -> WatchlistView:
        """Un-archive (M3.12.6). Its items were kept, so it comes back whole. If an ACTIVE list
        has taken its name meanwhile, that is a name conflict (rename one of them first)."""

        watchlist = (
            await self._session.execute(
                select(Watchlist)
                .where(
                    Watchlist.watchlist_id == watchlist_id,
                    Watchlist.owner_user_id == owner_id,
                    Watchlist.archived_at.is_not(None),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if watchlist is None:
            raise WatchlistNotFoundError(str(watchlist_id))
        last = (
            await self._session.execute(
                select(func.max(Watchlist.sort_order)).where(Watchlist.owner_user_id == owner_id)
            )
        ).scalar_one_or_none()

        def apply() -> None:
            watchlist.archived_at = None
            watchlist.sort_order = ordering.append_position(last)
            self._touch(watchlist)

        await self._flush_unique(watchlist, apply)
        return _view(watchlist, await self._count(watchlist_id))

    async def archive(self, owner_id: uuid.UUID, watchlist_id: uuid.UUID) -> None:
        """Archive, never destroy (M3.12.6). Items and instruments are untouched."""

        watchlist = await self._owned(owner_id, watchlist_id, lock=True)
        watchlist.archived_at = self._clock.now()
        self._touch(watchlist)
        await self._session.flush()

    async def reorder_watchlists(
        self, owner_id: uuid.UUID, ordered_ids: list[uuid.UUID]
    ) -> list[WatchlistView]:
        current = await self.list_watchlists(owner_id)
        if sorted(ordered_ids, key=str) != sorted((w.watchlist_id for w in current), key=str) or (
            len(set(ordered_ids)) != len(ordered_ids)
        ):
            raise ReorderMismatchError("order must list every active watchlist exactly once")
        positions = dict(zip(ordered_ids, ordering.renumber(len(ordered_ids)), strict=True))
        for watchlist_id, position in positions.items():
            watchlist = await self._owned(owner_id, watchlist_id, lock=True)
            watchlist.sort_order = position
            self._touch(watchlist)
        await self._session.flush()
        return await self.list_watchlists(owner_id)

    # -- items -----------------------------------------------------------------------
    async def add_item(
        self,
        owner_id: uuid.UUID,
        watchlist_id: uuid.UUID,
        instrument_id: uuid.UUID,
        *,
        after_instrument_id: uuid.UUID | None = None,
        note: str | None = None,
    ) -> AddResult:
        watchlist = await self._owned(owner_id, watchlist_id, lock=True)
        if await self._session.get(Instrument, instrument_id) is None:
            raise InstrumentNotFoundError(str(instrument_id))

        existing = (
            await self._session.execute(
                select(WatchlistItem).where(
                    WatchlistItem.watchlist_id == watchlist_id,
                    WatchlistItem.instrument_id == instrument_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return AddResult(existing, True, watchlist.version)  # idempotent (M3.12.5)

        rows = list(
            (
                await self._session.execute(
                    select(WatchlistItem)
                    .where(WatchlistItem.watchlist_id == watchlist_id)
                    .order_by(WatchlistItem.sort_order)
                )
            )
            .scalars()
            .all()
        )
        position = self._insert_position(rows, after_instrument_id)
        now = self._clock.now()
        item = WatchlistItem(
            watchlist_id=watchlist_id,
            instrument_id=instrument_id,
            sort_order=position if position is not None else 0,
            note=note,
            added_at=now,
            updated_at=now,
        )
        if position is None:
            # gap exhausted: renumber the list, then place the new row after its anchor
            await self._renumber_with(rows, item, after_instrument_id)
        else:
            self._session.add(item)
        self._touch(watchlist)
        await self._session.flush()
        return AddResult(item, False, watchlist.version)

    async def remove_item(
        self, owner_id: uuid.UUID, watchlist_id: uuid.UUID, instrument_id: uuid.UUID
    ) -> bool:
        watchlist = await self._owned(owner_id, watchlist_id, lock=True)
        item = (
            await self._session.execute(
                select(WatchlistItem).where(
                    WatchlistItem.watchlist_id == watchlist_id,
                    WatchlistItem.instrument_id == instrument_id,
                )
            )
        ).scalar_one_or_none()
        if item is None:
            return False
        await self._session.delete(item)
        self._touch(watchlist)
        await self._session.flush()
        return True

    async def reorder_items(
        self,
        owner_id: uuid.UUID,
        watchlist_id: uuid.UUID,
        ordered_instrument_ids: list[uuid.UUID],
        expected_version: int,
    ) -> WatchlistView:
        watchlist = await self._owned(owner_id, watchlist_id, lock=True)
        self._check_version(watchlist, expected_version)
        rows = (
            (
                await self._session.execute(
                    select(WatchlistItem).where(WatchlistItem.watchlist_id == watchlist_id)
                )
            )
            .scalars()
            .all()
        )
        by_instrument = {row.instrument_id: row for row in rows}
        if len(set(ordered_instrument_ids)) != len(ordered_instrument_ids) or set(
            ordered_instrument_ids
        ) != set(by_instrument):
            raise ReorderMismatchError("order must list every item in the watchlist exactly once")
        for instrument_id, position in zip(
            ordered_instrument_ids, ordering.renumber(len(rows)), strict=True
        ):
            by_instrument[instrument_id].sort_order = position
        self._touch(watchlist)
        await self._session.flush()
        return await self.get(owner_id, watchlist_id)

    async def set_note(
        self,
        owner_id: uuid.UUID,
        watchlist_id: uuid.UUID,
        instrument_id: uuid.UUID,
        note: str | None,
    ) -> bool:
        watchlist = await self._owned(owner_id, watchlist_id, lock=True)
        item = (
            await self._session.execute(
                select(WatchlistItem).where(
                    WatchlistItem.watchlist_id == watchlist_id,
                    WatchlistItem.instrument_id == instrument_id,
                )
            )
        ).scalar_one_or_none()
        if item is None:
            return False
        item.note = note
        item.updated_at = self._clock.now()
        self._touch(watchlist)
        await self._session.flush()
        return True

    # -- helpers ---------------------------------------------------------------------
    async def _owned(
        self, owner_id: uuid.UUID, watchlist_id: uuid.UUID, *, lock: bool = False
    ) -> Watchlist:
        statement = select(Watchlist).where(
            Watchlist.watchlist_id == watchlist_id,
            Watchlist.owner_user_id == owner_id,
            Watchlist.archived_at.is_(None),
        )
        if lock:
            statement = statement.with_for_update()
        watchlist = (await self._session.execute(statement)).scalar_one_or_none()
        if watchlist is None:
            raise WatchlistNotFoundError(str(watchlist_id))
        return watchlist

    def _touch(self, watchlist: Watchlist) -> None:
        watchlist.version += 1
        watchlist.updated_at = self._clock.now()

    @staticmethod
    def _check_version(watchlist: Watchlist, expected: int) -> None:
        if watchlist.version != expected:
            raise WatchlistVersionConflictError(watchlist.version)

    async def _flush_unique(
        self, watchlist: Watchlist, apply: Callable[[], None] | None = None
    ) -> None:
        """Flush inside a SAVEPOINT so a unique-name violation is a clean conflict. ``apply``
        performs the mutation INSIDE the savepoint: ``begin_nested()`` flushes pending changes
        before it opens, so mutating first would raise the violation in the OUTER transaction
        and poison the whole session."""

        try:
            async with self._session.begin_nested():
                if apply is not None:
                    apply()
                self._session.add(watchlist)
                await self._session.flush()
        except IntegrityError as exc:
            # no attribute access here: the savepoint rollback expired the instance, and a lazy
            # refresh outside an await would raise MissingGreenlet
            raise WatchlistNameConflictError("a watchlist with that name already exists") from exc

    async def _count(self, watchlist_id: uuid.UUID) -> int:
        return (
            await self._session.execute(
                select(func.count())
                .select_from(WatchlistItem)
                .where(WatchlistItem.watchlist_id == watchlist_id)
            )
        ).scalar_one()

    async def _items(self, watchlist_id: uuid.UUID) -> tuple[ItemView, ...]:
        rows = (
            await self._session.execute(
                select(WatchlistItem, Instrument, Venue.mic)
                .join(Instrument, Instrument.instrument_id == WatchlistItem.instrument_id)
                .outerjoin(Venue, Venue.venue_id == Instrument.primary_venue_id)
                .where(WatchlistItem.watchlist_id == watchlist_id)
                .order_by(WatchlistItem.sort_order, WatchlistItem.watchlist_item_id)
            )
        ).all()
        return tuple(
            ItemView(
                watchlist_item_id=item.watchlist_item_id,
                instrument_id=item.instrument_id,
                sort_order=item.sort_order,
                note=item.note,
                added_at=item.added_at,
                symbol=instrument.display_symbol,
                name=instrument.display_name,
                instrument_type=instrument.instrument_type,
                lifecycle_status=instrument.lifecycle_status,
                market_mic=mic,
            )
            for item, instrument, mic in rows
        )

    @staticmethod
    def _insert_position(
        rows: list[WatchlistItem], after_instrument_id: uuid.UUID | None
    ) -> int | None:
        if after_instrument_id is None:
            return ordering.append_position(rows[-1].sort_order if rows else None)
        for index, row in enumerate(rows):
            if row.instrument_id == after_instrument_id:
                following = rows[index + 1].sort_order if index + 1 < len(rows) else None
                return ordering.between(row.sort_order, following)
        raise ReorderMismatchError("after_instrument_id is not in this watchlist")

    async def _renumber_with(
        self,
        rows: list[WatchlistItem],
        new_item: WatchlistItem,
        after_instrument_id: uuid.UUID | None,
    ) -> None:
        sequence = list(rows)
        index = next(
            (i for i, row in enumerate(sequence) if row.instrument_id == after_instrument_id),
            len(sequence) - 1,
        )
        sequence.insert(index + 1, new_item)
        for row, position in zip(sequence, ordering.renumber(len(sequence)), strict=True):
            row.sort_order = position
        self._session.add(new_item)


def _view(watchlist: Watchlist, item_count: int, items: tuple[ItemView, ...] = ()) -> WatchlistView:
    return WatchlistView(
        watchlist_id=watchlist.watchlist_id,
        name=watchlist.name,
        sort_order=watchlist.sort_order,
        version=watchlist.version,
        item_count=item_count,
        created_at=watchlist.created_at,
        updated_at=watchlist.updated_at,
        items=items,
    )
