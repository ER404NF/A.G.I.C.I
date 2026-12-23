"""Sections inside a watchlist, and the market notes shown beside it. Callers own the commit.

Sections only group the display: assigning an instrument to one, renaming it, or deleting it never
adds, removes or reorders a watchlist item (that is the watchlist service's job and keeps its own
version). A deleted section leaves its instruments in the list, unsectioned.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.models import Instrument
from trading_platform.news.models import NewsItem
from trading_platform.watchlists.models import (
    MarketNote,
    Watchlist,
    WatchlistItem,
    WatchlistSection,
)

NAME_MAX = 60
SECTIONS_MAX = 20
NOTE_MAX = 2000


class SectionError(ValueError):
    """A request that cannot be served: something unknown, or a bad value."""


class SectionConflict(SectionError):
    """A valid request that clashes with what is already there."""


def clean_section_name(raw: str) -> tuple[str, str]:
    name = " ".join(raw.split())
    if not name or len(name) > NAME_MAX:
        raise SectionError(f"a section name is 1 to {NAME_MAX} characters")
    # casefold can lengthen a name (a German sharp s becomes "ss"); the column holds NAME_MAX
    return name, name.casefold()[:NAME_MAX]


@dataclass(frozen=True)
class SectionView:
    section_id: uuid.UUID
    name: str
    sort_order: int
    instrument_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class Layout:
    sections: tuple[SectionView, ...]
    unsectioned: tuple[uuid.UUID, ...]


class SectionService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _watchlist(self, owner_id: uuid.UUID, watchlist_id: uuid.UUID) -> Watchlist:
        found = await self._session.scalar(
            select(Watchlist).where(
                Watchlist.watchlist_id == watchlist_id,
                Watchlist.owner_user_id == owner_id,
                Watchlist.archived_at.is_(None),
            )
        )
        if found is None:
            raise SectionError("unknown watchlist")
        return found

    async def _section(self, watchlist_id: uuid.UUID, section_id: uuid.UUID) -> WatchlistSection:
        found = await self._session.scalar(
            select(WatchlistSection).where(
                WatchlistSection.section_id == section_id,
                WatchlistSection.watchlist_id == watchlist_id,
            )
        )
        if found is None:
            raise SectionError("unknown section")
        return found

    async def layout(self, owner_id: uuid.UUID, watchlist_id: uuid.UUID) -> Layout:
        await self._watchlist(owner_id, watchlist_id)
        return await self._layout(watchlist_id)

    async def _layout(self, watchlist_id: uuid.UUID) -> Layout:
        sections = (
            (
                await self._session.execute(
                    select(WatchlistSection)
                    .where(WatchlistSection.watchlist_id == watchlist_id)
                    .order_by(WatchlistSection.sort_order, WatchlistSection.section_id)
                )
            )
            .scalars()
            .all()
        )
        items = (
            await self._session.execute(
                select(WatchlistItem.instrument_id, WatchlistItem.section_id)
                .where(WatchlistItem.watchlist_id == watchlist_id)
                .order_by(WatchlistItem.sort_order, WatchlistItem.watchlist_item_id)
            )
        ).all()
        by_section: dict[uuid.UUID | None, list[uuid.UUID]] = {}
        for instrument_id, section_id in items:
            by_section.setdefault(section_id, []).append(instrument_id)
        return Layout(
            sections=tuple(
                SectionView(
                    s.section_id, s.name, s.sort_order, tuple(by_section.get(s.section_id, []))
                )
                for s in sections
            ),
            unsectioned=tuple(by_section.get(None, [])),
        )

    async def create(self, owner_id: uuid.UUID, watchlist_id: uuid.UUID, raw: str) -> Layout:
        await self._watchlist(owner_id, watchlist_id)
        name, normalized = clean_section_name(raw)
        count = await self._session.scalar(
            select(func.count())
            .select_from(WatchlistSection)
            .where(WatchlistSection.watchlist_id == watchlist_id)
        )
        if (count or 0) >= SECTIONS_MAX:
            raise SectionConflict(f"a watchlist has at most {SECTIONS_MAX} sections")
        await self._unique(watchlist_id, normalized, except_id=None)
        top = await self._session.scalar(
            select(func.max(WatchlistSection.sort_order)).where(
                WatchlistSection.watchlist_id == watchlist_id
            )
        )
        self._session.add(
            WatchlistSection(
                watchlist_id=watchlist_id,
                name=name,
                normalized_name=normalized,
                sort_order=(top or 0) + 1,
            )
        )
        await self._session.flush()
        return await self._layout(watchlist_id)

    async def _unique(
        self, watchlist_id: uuid.UUID, normalized: str, *, except_id: uuid.UUID | None
    ) -> None:
        query = select(WatchlistSection.section_id).where(
            WatchlistSection.watchlist_id == watchlist_id,
            WatchlistSection.normalized_name == normalized,
        )
        if except_id is not None:
            query = query.where(WatchlistSection.section_id != except_id)
        if await self._session.scalar(query) is not None:
            raise SectionConflict("this watchlist already has a section with that name")

    async def rename(
        self, owner_id: uuid.UUID, watchlist_id: uuid.UUID, section_id: uuid.UUID, raw: str
    ) -> Layout:
        await self._watchlist(owner_id, watchlist_id)
        section = await self._section(watchlist_id, section_id)
        name, normalized = clean_section_name(raw)
        await self._unique(watchlist_id, normalized, except_id=section_id)
        section.name, section.normalized_name = name, normalized
        await self._session.flush()
        return await self._layout(watchlist_id)

    async def delete(
        self, owner_id: uuid.UUID, watchlist_id: uuid.UUID, section_id: uuid.UUID
    ) -> Layout:
        """Remove the grouping only: its instruments stay in the watchlist, unsectioned."""

        await self._watchlist(owner_id, watchlist_id)
        section = await self._section(watchlist_id, section_id)
        await self._session.execute(
            update(WatchlistItem)
            .where(WatchlistItem.section_id == section_id)
            .values(section_id=None)
        )
        await self._session.delete(section)
        await self._session.flush()
        return await self._layout(watchlist_id)

    async def reorder(
        self, owner_id: uuid.UUID, watchlist_id: uuid.UUID, section_ids: list[uuid.UUID]
    ) -> Layout:
        await self._watchlist(owner_id, watchlist_id)
        rows = {
            s.section_id: s
            for s in (
                await self._session.execute(
                    select(WatchlistSection).where(WatchlistSection.watchlist_id == watchlist_id)
                )
            )
            .scalars()
            .all()
        }
        if len(set(section_ids)) != len(section_ids) or set(section_ids) != set(rows):
            raise SectionError("the new order must list every section exactly once")
        for position, section_id in enumerate(section_ids, start=1):
            rows[section_id].sort_order = position
        await self._session.flush()
        return await self._layout(watchlist_id)

    async def assign(
        self,
        owner_id: uuid.UUID,
        watchlist_id: uuid.UUID,
        instrument_id: uuid.UUID,
        section_id: uuid.UUID | None,
    ) -> Layout:
        await self._watchlist(owner_id, watchlist_id)
        if section_id is not None:
            await self._section(watchlist_id, section_id)
        item = await self._session.scalar(
            select(WatchlistItem).where(
                WatchlistItem.watchlist_id == watchlist_id,
                WatchlistItem.instrument_id == instrument_id,
            )
        )
        if item is None:
            raise SectionError("unknown instrument in this watchlist")
        item.section_id = section_id
        await self._session.flush()
        return await self._layout(watchlist_id)


class NoteService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def notes(
        self, owner_id: uuid.UUID, *, dismissed: bool = False, limit: int = 50
    ) -> list[MarketNote]:
        query = select(MarketNote).where(MarketNote.owner_user_id == owner_id)
        query = query.where(
            MarketNote.dismissed_at.is_not(None) if dismissed else MarketNote.dismissed_at.is_(None)
        )
        rows = await self._session.execute(
            query.order_by(MarketNote.created_at.desc(), MarketNote.note_id).limit(limit)
        )
        return list(rows.scalars().all())

    async def _add(
        self,
        owner_id: uuid.UUID,
        text: str,
        *,
        source: str,
        instrument_id: uuid.UUID | None,
        news_id: uuid.UUID | None,
        now: datetime,
    ) -> MarketNote:
        text = text.strip()
        if not text or len(text) > NOTE_MAX:
            raise SectionError(f"a note is 1 to {NOTE_MAX} characters")
        if instrument_id is not None and await self._session.get(Instrument, instrument_id) is None:
            raise SectionError("unknown instrument")
        if news_id is not None and await self._session.get(NewsItem, news_id) is None:
            raise SectionError("unknown news article")
        note = MarketNote(
            owner_user_id=owner_id,
            text=text,
            source=source,
            instrument_id=instrument_id,
            news_id=news_id,
            created_at=now,
        )
        self._session.add(note)
        await self._session.flush()
        return note

    async def add_owner_note(
        self,
        owner_id: uuid.UUID,
        text: str,
        *,
        instrument_id: uuid.UUID | None,
        now: datetime,
    ) -> MarketNote:
        return await self._add(
            owner_id, text, source="OWNER", instrument_id=instrument_id, news_id=None, now=now
        )

    async def add_agent_note(
        self,
        owner_id: uuid.UUID,
        text: str,
        *,
        news_id: uuid.UUID,
        instrument_id: uuid.UUID | None,
        now: datetime,
    ) -> MarketNote:
        """For the news agent once it exists. It must cite the article the note rests on."""

        return await self._add(
            owner_id,
            text,
            source="NEWS_AGENT",
            instrument_id=instrument_id,
            news_id=news_id,
            now=now,
        )

    async def set_dismissed(
        self, owner_id: uuid.UUID, note_id: uuid.UUID, dismissed: bool, *, now: datetime
    ) -> MarketNote:
        note = await self._session.scalar(
            select(MarketNote).where(
                MarketNote.note_id == note_id, MarketNote.owner_user_id == owner_id
            )
        )
        if note is None:
            raise SectionError("unknown note")
        note.dismissed_at = now if dismissed else None
        await self._session.flush()
        return note
