"""Reconciliation for the identity-only reference sources (M3.8.4-M3.8.6).

One planner/applier serves Coinbase products, ECB reference pairs and Treasury securities. The
natural key of a row is its symbol (``BTC-USD``, ``EUR/USD``, a CUSIP), looked up among the
listing aliases THAT SOURCE created, so a reference row can never adopt (or be adopted by) an
instrument from another source.

* an unknown key creates an instrument (venue-less, or on a provider venue with no ISO MIC),
  a listing alias, the identifiers the source actually supplied, and a FIRST_SEEN event;
* a known key updates name/type and lifecycle; an instrument a person made DELISTED/SUSPENDED
  is never reactivated (reported instead);
* a Treasury security past its maturity date becomes MATURED, and reopenings of the same CUSIP
  are the same instrument;
* absence from a file never deactivates anything here: these files are current lists of a
  provider's products, not proof of delisting.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.enums import (
    AliasType,
    IngestStatus,
    InstrumentType,
    LifecycleStatus,
    StatusEventType,
)
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentIdentifier,
    InstrumentSourceRecord,
    InstrumentStatusEvent,
    ProviderInstrument,
    SourceSnapshot,
    Venue,
)
from trading_platform.instruments.normalization import (
    CryptoPairNormalizer,
    FxPairNormalizer,
    USListedSymbolNormalizer,
)
from trading_platform.instruments.reconcile_service import SnapshotNotReconcilableError
from trading_platform.instruments.sources.reference_sources import (
    COINBASE_SOURCE_ID,
    ECB_SOURCE_ID,
    REFERENCE_PARSERS,
)

WARNING_PROTECTED_LIFECYCLE = "LIFECYCLE_PROTECTED"
WARNING_TYPE_CHANGED = "TYPE_CHANGED"
_PROTECTED = (LifecycleStatus.DELISTED, LifecycleStatus.SUSPENDED)
_CONFIDENCE = Decimal("0.950")  # the source states the identity itself

_NORMALIZERS = {
    COINBASE_SOURCE_ID: CryptoPairNormalizer(),
    ECB_SOURCE_ID: FxPairNormalizer(),
}
_DEFAULT_NORMALIZER = USListedSymbolNormalizer()


def normalizer_for(
    source_id: str,
) -> CryptoPairNormalizer | FxPairNormalizer | USListedSymbolNormalizer:
    return _NORMALIZERS.get(source_id, _DEFAULT_NORMALIZER)  # type: ignore[return-value]


@dataclass(frozen=True)
class RefRow:
    symbol: str
    name: str
    instrument_type: InstrumentType
    lifecycle: LifecycleStatus
    base_currency: str | None = None
    quote_currency: str | None = None
    maturity_date: date | None = None
    venue_name: str | None = None
    identifiers: tuple[tuple[str, str], ...] = ()
    provider_id: str | None = None
    provider_status: str | None = None
    tradable: bool | None = None


@dataclass(frozen=True)
class ExistingRef:
    instrument_id: str
    name: str
    instrument_type: InstrumentType
    lifecycle: LifecycleStatus
    maturity_date: date | None


@dataclass(frozen=True)
class RefUpdate:
    instrument_id: str
    row: RefRow
    lifecycle: LifecycleStatus  # the lifecycle to store (may equal the current one)
    new_name: str | None = None
    new_type: InstrumentType | None = None


@dataclass(frozen=True)
class RefWarning:
    code: str
    message: str


@dataclass
class RefPlan:
    creates: list[tuple[RefRow, LifecycleStatus]] = field(default_factory=list)
    updates: list[RefUpdate] = field(default_factory=list)
    provider_only: list[tuple[str, RefRow]] = field(default_factory=list)  # (instrument_id, row)
    unchanged: int = 0
    warnings: list[RefWarning] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        return {
            "created": len(self.creates),
            "updated": len(self.updates),
            "unchanged": self.unchanged,
            "warnings": len(self.warnings),
        }


def _lifecycle_for(row: RefRow, today: date) -> LifecycleStatus:
    if row.maturity_date is not None and row.maturity_date < today:
        return LifecycleStatus.MATURED
    return row.lifecycle


def plan_reference(
    rows: Sequence[RefRow],
    existing: Mapping[str, ExistingRef],
    *,
    normalize: CryptoPairNormalizer | FxPairNormalizer | USListedSymbolNormalizer,
    today: date,
) -> RefPlan:
    """``existing`` is keyed by the NORMALIZED symbol."""

    plan = RefPlan()
    for row in rows:
        target_life = _lifecycle_for(row, today)
        current = existing.get(normalize.normalize_for_match(row.symbol))
        if current is None:
            plan.creates.append((row, target_life))
            continue

        lifecycle = target_life
        if current.lifecycle in _PROTECTED and target_life is not current.lifecycle:
            lifecycle = current.lifecycle  # a person's decision outranks a source's snapshot
            if target_life is LifecycleStatus.ACTIVE:
                plan.warnings.append(
                    RefWarning(
                        WARNING_PROTECTED_LIFECYCLE,
                        f"{row.symbol} is {current.lifecycle.value} locally but the source "
                        "still lists it; not reactivated",
                    )
                )
        new_name = row.name if row.name != current.name else None
        new_type = (
            row.instrument_type if row.instrument_type is not current.instrument_type else None
        )
        if new_type is not None:
            plan.warnings.append(
                RefWarning(
                    WARNING_TYPE_CHANGED,
                    f"{row.symbol}: type {current.instrument_type.value} -> "
                    f"{new_type.value} as stated by the source",
                )
            )
        maturity_changed = row.maturity_date != current.maturity_date
        if new_name or new_type or lifecycle is not current.lifecycle or maturity_changed:
            plan.updates.append(
                RefUpdate(current.instrument_id, row, lifecycle, new_name, new_type)
            )
        else:
            plan.unchanged += 1
            if row.provider_id is not None:  # keep the provider mapping's last_seen fresh
                plan.provider_only.append((current.instrument_id, row))
    return plan


# -- database side ---------------------------------------------------------------------------
async def _load_rows(session: AsyncSession, snapshot_id: uuid.UUID) -> tuple[str, list[RefRow]]:
    snapshot = await session.get(SourceSnapshot, snapshot_id)
    if snapshot is None:
        raise SnapshotNotReconcilableError(f"unknown snapshot {snapshot_id}")
    if snapshot.source_id not in REFERENCE_PARSERS:
        raise SnapshotNotReconcilableError("not a reference-source snapshot")
    if snapshot.ingest_status != IngestStatus.STAGED.value:
        raise SnapshotNotReconcilableError(
            f"snapshot is {snapshot.ingest_status}; only STAGED snapshots can be reconciled"
        )
    records = (
        (
            await session.execute(
                select(InstrumentSourceRecord)
                .where(InstrumentSourceRecord.snapshot_id == snapshot_id)
                .order_by(InstrumentSourceRecord.source_key)
            )
        )
        .scalars()
        .all()
    )
    rows: list[RefRow] = []
    for record in records:
        raw = record.raw_record
        maturity = raw.get("maturity_date")
        rows.append(
            RefRow(
                symbol=raw["symbol"],
                name=raw["name"],
                instrument_type=InstrumentType(raw["instrument_type"]),
                lifecycle=LifecycleStatus(raw.get("lifecycle", "ACTIVE")),
                base_currency=raw.get("base_currency"),
                quote_currency=raw.get("quote_currency"),
                maturity_date=date.fromisoformat(maturity) if maturity else None,
                venue_name=raw.get("venue_name"),
                identifiers=tuple((str(a), str(b)) for a, b in raw.get("identifiers", [])),
                provider_id=raw.get("provider_id"),
                provider_status=raw.get("provider_status"),
                tradable=raw.get("tradable"),
            )
        )
    return snapshot.source_id, rows


async def _existing(session: AsyncSession, source_id: str) -> dict[str, ExistingRef]:
    normalize = normalizer_for(source_id)
    found: dict[str, ExistingRef] = {}
    for alias, instrument in (
        await session.execute(
            select(InstrumentAlias, Instrument)
            .join(Instrument, Instrument.instrument_id == InstrumentAlias.instrument_id)
            .where(
                InstrumentAlias.source_id == source_id,
                InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
                InstrumentAlias.valid_to.is_(None),
            )
        )
    ).tuples():
        found[normalize.normalize_for_match(alias.alias_value)] = ExistingRef(
            instrument_id=str(instrument.instrument_id),
            name=instrument.display_name,
            instrument_type=InstrumentType(instrument.instrument_type),
            lifecycle=LifecycleStatus(instrument.lifecycle_status),
            maturity_date=instrument.maturity_date,
        )
    return found


async def build_reference_plan(
    factory: async_sessionmaker[AsyncSession], snapshot_id: uuid.UUID, *, today: date
) -> RefPlan:
    """Dry run: read-only."""

    async with factory() as session:
        source_id, rows = await _load_rows(session, snapshot_id)
        existing = await _existing(session, source_id)
        return plan_reference(rows, existing, normalize=normalizer_for(source_id), today=today)


async def _venue_id(
    session: AsyncSession, name: str, source_id: str, now: datetime, cache: dict[str, uuid.UUID]
) -> uuid.UUID:
    if name in cache:
        return cache[name]
    venue = (
        await session.execute(
            select(Venue).where(
                Venue.mic.is_(None), Venue.name == name, Venue.source_id == source_id
            )
        )
    ).scalar_one_or_none()
    if venue is None:
        venue = Venue(
            mic=None,  # a provider venue: there is no suitable ISO MIC
            name=name,
            lifecycle_status=LifecycleStatus.ACTIVE.value,
            source_id=source_id,
            source_observed_at=now,
        )
        session.add(venue)
        await session.flush()
    cache[name] = venue.venue_id
    return venue.venue_id


async def _upsert_provider(
    session: AsyncSession, instrument_id: uuid.UUID, row: RefRow, now: datetime
) -> None:
    if row.provider_id is None:
        return
    existing = (
        await session.execute(
            select(ProviderInstrument).where(
                ProviderInstrument.provider_id == row.provider_id,
                ProviderInstrument.provider_symbol == row.symbol,
                ProviderInstrument.provider_asset_id.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            ProviderInstrument(
                instrument_id=instrument_id,
                provider_id=row.provider_id,
                provider_symbol=row.symbol,
                provider_status=row.provider_status,
                tradable=row.tradable,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        return
    existing.provider_status = row.provider_status
    existing.tradable = row.tradable
    existing.last_seen_at = now


async def apply_reference_plan(
    factory: async_sessionmaker[AsyncSession],
    plan: RefPlan,
    snapshot_id: uuid.UUID,
    *,
    observed_at: datetime,
) -> dict[str, int]:
    """Write the plan atomically and mark the snapshot RECONCILED."""

    venue_cache: dict[str, uuid.UUID] = {}
    async with factory() as session:
        source_id, _ = await _load_rows(session, snapshot_id)  # re-validates STAGED
        normalize = normalizer_for(source_id)

        for row, lifecycle in plan.creates:
            venue_id = (
                await _venue_id(session, row.venue_name, source_id, observed_at, venue_cache)
                if row.venue_name
                else None
            )
            instrument = Instrument(
                instrument_type=row.instrument_type.value,
                display_symbol=row.symbol,
                display_name=row.name,
                primary_venue_id=venue_id,
                base_currency=row.base_currency,
                quote_currency=row.quote_currency,
                maturity_date=row.maturity_date,
                lifecycle_status=lifecycle.value,
                classification_source=source_id,
                classification_confidence=_CONFIDENCE,
            )
            session.add(instrument)
            await session.flush()
            session.add(
                InstrumentAlias(
                    instrument_id=instrument.instrument_id,
                    alias_type=AliasType.LISTING_SYMBOL.value,
                    alias_value=row.symbol,
                    normalized_alias=normalize.normalize_for_match(row.symbol),
                    venue_id=venue_id,
                    source_id=source_id,
                    is_primary=True,
                )
            )
            for id_type, id_value in row.identifiers:
                session.add(
                    InstrumentIdentifier(
                        instrument_id=instrument.instrument_id,
                        id_type=id_type,
                        id_value=id_value,
                        source_id=source_id,
                    )
                )
            session.add(
                InstrumentStatusEvent(
                    instrument_id=instrument.instrument_id,
                    event_type=StatusEventType.FIRST_SEEN.value,
                    effective_at=None,
                    observed_at=observed_at,
                    source_id=source_id,
                    source_snapshot_id=snapshot_id,
                    details={"lifecycle": lifecycle.value},
                )
            )
            await _upsert_provider(session, instrument.instrument_id, row, observed_at)

        for update in plan.updates:
            target = await session.get(Instrument, uuid.UUID(update.instrument_id))
            if target is None:
                continue
            previous = LifecycleStatus(target.lifecycle_status)
            if update.new_name is not None:
                target.display_name = update.new_name
            if update.new_type is not None:
                target.instrument_type = update.new_type.value
            target.maturity_date = update.row.maturity_date
            if update.lifecycle is not previous:
                target.lifecycle_status = update.lifecycle.value
                event = {
                    LifecycleStatus.ACTIVE: StatusEventType.ACTIVATED,
                    LifecycleStatus.MATURED: StatusEventType.MATURED,
                }.get(update.lifecycle, StatusEventType.DEACTIVATED)
                session.add(
                    InstrumentStatusEvent(
                        instrument_id=target.instrument_id,
                        event_type=event.value,
                        effective_at=None,
                        observed_at=observed_at,
                        source_id=source_id,
                        source_snapshot_id=snapshot_id,
                        details={"from": previous.value, "to": update.lifecycle.value},
                    )
                )
            target.updated_at = observed_at
            await _upsert_provider(session, target.instrument_id, update.row, observed_at)

        for instrument_id, row in plan.provider_only:
            await _upsert_provider(session, uuid.UUID(instrument_id), row, observed_at)

        snapshot = await session.get(SourceSnapshot, snapshot_id)
        if snapshot is not None:
            snapshot.ingest_status = IngestStatus.RECONCILED.value
        await session.commit()
        return plan.summary()
