"""Watchlist import/export against the database (M3.12.9).

Import resolution order (first hit wins; nothing is ever matched on a company/fund
NAME alone):

1. the same local instrument UUID;
2. a stable external identifier (CUSIP, or SEC CIK via the issuer) — narrowed by venue
   and type when it maps to more than one instrument (share classes);
3. exact current symbol + venue (+ type when given);
4. a provider mapping (``provider_hint`` = ``<provider_id>:<provider_symbol>``);
5. unresolved.

More than one remaining candidate is ``ambiguous`` and is reported, never silently
picked or dropped. ``dry_run`` performs the same resolution and writes nothing.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.clock import Clock
from trading_platform.instruments.enums import AliasType, IdentifierType, IssuerIdentifierType
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentIdentifier,
    IssuerIdentifier,
    IssuerInstrumentLink,
    ProviderInstrument,
    Venue,
)
from trading_platform.instruments.normalization import USListedSymbolNormalizer
from trading_platform.watchlists.models import Watchlist, WatchlistItem
from trading_platform.watchlists.portability import (
    ExportItem,
    ExportList,
    ImportedItem,
    ImportedList,
)
from trading_platform.watchlists.service import (
    InvalidWatchlistNameError,
    WatchlistService,
    clean_name,
)

_SYMBOLS = USListedSymbolNormalizer()
_MAX_AMBIGUOUS_CANDIDATES = 10


@dataclass(frozen=True)
class Resolution:
    status: str  # RESOLVED | AMBIGUOUS | UNRESOLVED
    instrument_id: uuid.UUID | None = None
    method: str | None = None
    candidates: tuple[uuid.UUID, ...] = ()
    reason: str | None = None


@dataclass
class ListReport:
    name: str
    would_create: bool = False
    would_add: list[dict[str, Any]] = field(default_factory=list)
    already_present: list[dict[str, Any]] = field(default_factory=list)
    ambiguous: list[dict[str, Any]] = field(default_factory=list)
    unresolved: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "would_create": self.would_create,
            "would_add": self.would_add,
            "already_present": self.already_present,
            "ambiguous": self.ambiguous,
            "unresolved": self.unresolved,
            "error": self.error,
        }


@dataclass
class ImportReport:
    dry_run: bool
    lists: list[ListReport] = field(default_factory=list)

    def totals(self) -> dict[str, int]:
        return {
            "would_create": sum(1 for r in self.lists if r.would_create),
            "would_add": sum(len(r.would_add) for r in self.lists),
            "already_present": sum(len(r.already_present) for r in self.lists),
            "ambiguous": sum(len(r.ambiguous) for r in self.lists),
            "unresolved": sum(len(r.unresolved) for r in self.lists),
        }


class InstrumentResolver:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve(self, item: ImportedItem) -> Resolution:
        if item.instrument_id is not None:
            if await self._session.get(Instrument, item.instrument_id) is not None:
                return Resolution("RESOLVED", item.instrument_id, "local_uuid")

        found = await self._by_identifier(item)
        if found is not None:
            return found

        if item.symbol and item.market_mic:
            found = await self._by_symbol(item.symbol, item.market_mic, item.instrument_type)
            if found is not None:
                return found
        elif item.symbol and not (item.cusip or item.sec_cik or item.provider_hint):
            candidates = await self._symbol_candidates(item.symbol, None, item.instrument_type)
            if candidates:
                return Resolution(
                    "AMBIGUOUS",
                    candidates=tuple(candidates[:_MAX_AMBIGUOUS_CANDIDATES]),
                    reason="symbol without a market_mic is not enough to identify an instrument",
                )

        if item.provider_hint and ":" in item.provider_hint:
            found = await self._by_provider(item.provider_hint)
            if found is not None:
                return found

        return Resolution("UNRESOLVED", reason="no identifier, symbol+market or mapping matched")

    # -- step 2 ----------------------------------------------------------------------
    async def _by_identifier(self, item: ImportedItem) -> Resolution | None:
        candidates: list[uuid.UUID] = []
        if item.cusip:
            rows = await self._session.execute(
                select(InstrumentIdentifier.instrument_id).where(
                    InstrumentIdentifier.id_type == IdentifierType.CUSIP.value,
                    InstrumentIdentifier.id_value == item.cusip.upper(),
                )
            )
            candidates = list(dict.fromkeys(rows.scalars().all()))
        if not candidates and item.sec_cik:
            cik = item.sec_cik.strip().zfill(10)
            rows = await self._session.execute(
                select(IssuerInstrumentLink.instrument_id)
                .join(
                    IssuerIdentifier, IssuerIdentifier.issuer_id == IssuerInstrumentLink.issuer_id
                )
                .where(
                    IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value,
                    IssuerIdentifier.id_value == cik,
                )
            )
            candidates = list(dict.fromkeys(rows.scalars().all()))
        if not candidates:
            return None
        narrowed = await self._narrow(candidates, item)
        # nothing left after narrowing: fall through to the next resolution step
        return self._verdict(narrowed, "external_identifier") if narrowed else None

    async def _narrow(self, ids: list[uuid.UUID], item: ImportedItem) -> list[uuid.UUID]:
        if len(ids) <= 1:
            return ids
        statement = (
            select(
                Instrument.instrument_id,
                Instrument.display_symbol,
                Instrument.instrument_type,
                Venue.mic,
            )
            .outerjoin(Venue, Venue.venue_id == Instrument.primary_venue_id)
            .where(Instrument.instrument_id.in_(ids))
        )
        kept: list[uuid.UUID] = []
        for instrument_id, symbol, instrument_type, mic in (
            await self._session.execute(statement)
        ).all():
            if item.market_mic and mic != item.market_mic.upper():
                continue
            if item.instrument_type and instrument_type != item.instrument_type.upper():
                continue
            if item.symbol and _SYMBOLS.normalize_for_match(symbol) != _SYMBOLS.normalize_for_match(
                item.symbol
            ):
                continue
            kept.append(instrument_id)
        return kept

    # -- step 3 ----------------------------------------------------------------------
    async def _symbol_candidates(
        self, symbol: str, mic: str | None, instrument_type: str | None
    ) -> list[uuid.UUID]:
        statement = (
            select(InstrumentAlias.instrument_id, Instrument.instrument_type)
            .join(Instrument, Instrument.instrument_id == InstrumentAlias.instrument_id)
            .outerjoin(Venue, Venue.venue_id == InstrumentAlias.venue_id)
            .where(
                InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
                InstrumentAlias.valid_to.is_(None),
                InstrumentAlias.normalized_alias == _SYMBOLS.normalize_for_match(symbol),
                Instrument.lifecycle_status == "ACTIVE",
            )
        )
        if mic:
            statement = statement.where(Venue.mic == mic.upper())
        rows = (await self._session.execute(statement)).all()
        wanted = instrument_type.upper() if instrument_type else None
        return list(dict.fromkeys(iid for iid, itype in rows if wanted is None or itype == wanted))

    async def _by_symbol(
        self, symbol: str, mic: str, instrument_type: str | None
    ) -> Resolution | None:
        candidates = await self._symbol_candidates(symbol, mic, instrument_type)
        return self._verdict(candidates, "symbol_and_market") if candidates else None

    # -- step 4 ----------------------------------------------------------------------
    async def _by_provider(self, provider_hint: str) -> Resolution | None:
        provider_id, _, provider_symbol = provider_hint.partition(":")
        rows = await self._session.execute(
            select(ProviderInstrument.instrument_id).where(
                ProviderInstrument.provider_id == provider_id.strip(),
                ProviderInstrument.provider_symbol == provider_symbol.strip(),
            )
        )
        candidates = list(dict.fromkeys(rows.scalars().all()))
        return self._verdict(candidates, "provider_mapping") if candidates else None

    @staticmethod
    def _verdict(candidates: list[uuid.UUID], method: str) -> Resolution:
        if len(candidates) == 1:
            return Resolution("RESOLVED", candidates[0], method)
        if not candidates:
            return Resolution("UNRESOLVED", reason=f"{method} matched nothing after narrowing")
        return Resolution(
            "AMBIGUOUS",
            candidates=tuple(candidates[:_MAX_AMBIGUOUS_CANDIDATES]),
            method=method,
            reason="more than one instrument matches",
        )


async def import_watchlists(
    session: AsyncSession,
    clock: Clock,
    owner_id: uuid.UUID,
    lists: list[ImportedList],
    *,
    dry_run: bool,
) -> ImportReport:
    """Resolve and (unless ``dry_run``) apply an import in the caller's transaction."""

    service = WatchlistService(session, clock)
    resolver = InstrumentResolver(session)
    report = ImportReport(dry_run=dry_run)

    for imported in lists:
        entry = ListReport(name=imported.name)
        report.lists.append(entry)
        try:
            cleaned = clean_name(imported.name)
        except InvalidWatchlistNameError as exc:
            entry.error = str(exc)
            continue
        entry.name = cleaned

        existing = await service.find_active_by_name(owner_id, cleaned)
        entry.would_create = existing is None
        watchlist_id = existing.watchlist_id if existing else None
        if not dry_run and watchlist_id is None:
            watchlist_id = (await service.create(owner_id, cleaned)).watchlist_id

        present: set[uuid.UUID] = set()
        if watchlist_id is not None:
            present = set(
                (
                    await session.execute(
                        select(WatchlistItem.instrument_id).where(
                            WatchlistItem.watchlist_id == watchlist_id
                        )
                    )
                )
                .scalars()
                .all()
            )
        planned: set[uuid.UUID] = set()

        for item in imported.items:
            resolution = await resolver.resolve(item)
            label = item.symbol or (str(item.instrument_id) if item.instrument_id else None)
            if resolution.status == "AMBIGUOUS":
                entry.ambiguous.append(
                    {
                        "row": item.row,
                        "symbol": label,
                        "candidates": [str(c) for c in resolution.candidates],
                        "reason": resolution.reason,
                    }
                )
                continue
            if resolution.status != "RESOLVED" or resolution.instrument_id is None:
                entry.unresolved.append(
                    {
                        "row": item.row,
                        "symbol": label,
                        "name": item.name,
                        "reason": resolution.reason,
                    }
                )
                continue

            instrument_id = resolution.instrument_id
            row = {
                "row": item.row,
                "instrument_id": str(instrument_id),
                "symbol": label,
                "method": resolution.method,
            }
            if instrument_id in present or instrument_id in planned:
                entry.already_present.append(row)
                continue
            planned.add(instrument_id)
            entry.would_add.append(row)
            if not dry_run and watchlist_id is not None:
                await service.add_item(owner_id, watchlist_id, instrument_id, note=item.note)
    return report


async def gather_export(session: AsyncSession, owner_id: uuid.UUID) -> list[ExportList]:
    """The owner's ACTIVE lists with human-recoverable identity fields per item."""

    rows = await session.execute(
        select(Watchlist)
        .where(Watchlist.owner_user_id == owner_id, Watchlist.archived_at.is_(None))
        .order_by(Watchlist.sort_order, Watchlist.watchlist_id)
    )
    exported: list[ExportList] = []
    for watchlist in rows.scalars().all():
        item_rows = (
            await session.execute(
                select(WatchlistItem, Instrument, Venue.mic)
                .join(Instrument, Instrument.instrument_id == WatchlistItem.instrument_id)
                .outerjoin(Venue, Venue.venue_id == Instrument.primary_venue_id)
                .where(WatchlistItem.watchlist_id == watchlist.watchlist_id)
                .order_by(WatchlistItem.sort_order, WatchlistItem.watchlist_item_id)
            )
        ).all()
        items: list[ExportItem] = []
        for position, (item, instrument, mic) in enumerate(item_rows, start=1):
            cusip = (
                await session.execute(
                    select(InstrumentIdentifier.id_value)
                    .where(
                        InstrumentIdentifier.instrument_id == instrument.instrument_id,
                        InstrumentIdentifier.id_type == IdentifierType.CUSIP.value,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            cik = (
                await session.execute(
                    select(IssuerIdentifier.id_value)
                    .join(
                        IssuerInstrumentLink,
                        IssuerInstrumentLink.issuer_id == IssuerIdentifier.issuer_id,
                    )
                    .where(
                        IssuerInstrumentLink.instrument_id == instrument.instrument_id,
                        IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            items.append(
                ExportItem(
                    position=position,
                    instrument_id=instrument.instrument_id,
                    symbol=instrument.display_symbol,
                    name=instrument.display_name,
                    market_mic=mic,
                    instrument_type=instrument.instrument_type,
                    cusip=cusip,
                    sec_cik=cik,
                    note=item.note,
                )
            )
        exported.append(ExportList(name=watchlist.name, items=tuple(items)))
    return exported
