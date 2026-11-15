"""Database side of U.S. listing reconciliation (M3.8.1, M3.19).

``build_plan`` reads staged rows of one accepted snapshot and the canonical state,
and returns the pure plan WITHOUT writing anything (dry-run, M3.7.1). ``apply_plan``
writes it in a single transaction: either every create/update/event/candidate lands
or none does.

Only snapshots whose ingest status is ``STAGED`` can be reconciled — a ``REJECTED``
snapshot never reaches this code (M3.7.3) — and a successful apply moves the
snapshot to ``RECONCILED``, so applying twice is refused.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.enums import (
    AliasType,
    CandidateStatus,
    IngestStatus,
    InstrumentType,
    LifecycleStatus,
    StatusEventType,
)
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentReconciliationCandidate,
    InstrumentSourceRecord,
    InstrumentStatusEvent,
    SourceSnapshot,
    Venue,
)
from trading_platform.instruments.normalization import USListedSymbolNormalizer
from trading_platform.instruments.reconciliation import (
    KIND_MISSING_PENDING,
    KIND_REAPPEARED,
    ExistingListing,
    ReconciliationPlan,
    StagedListing,
    plan_us_listings,
)

_SYMBOLS = USListedSymbolNormalizer()

# Display names for MICs the Nasdaq Trader directories reference, used ONLY to create
# a venue row when none exists yet. The ISO MIC importer later enriches/overwrites
# these; the MIC itself is the stable attribute.
_VENUE_NAMES = {
    "XNAS": "NASDAQ Stock Market",
    "XNYS": "New York Stock Exchange",
    "XASE": "NYSE American",
    "ARCX": "NYSE Arca",
    "BATS": "Cboe BZX Exchange",
    "IEXG": "Investors Exchange",
    "XIST": "Borsa Istanbul",
}
_VENUE_COUNTRY = {
    "XNAS": "US",
    "XNYS": "US",
    "XASE": "US",
    "ARCX": "US",
    "BATS": "US",
    "IEXG": "US",
    "XIST": "TR",
}
_DIRECTORY_SOURCE = "nasdaq_trader_directory"


class SnapshotNotReconcilableError(RuntimeError):
    pass


async def _load_snapshot(session: AsyncSession, snapshot_id: uuid.UUID) -> SourceSnapshot:
    snapshot = await session.get(SourceSnapshot, snapshot_id)
    if snapshot is None:
        raise SnapshotNotReconcilableError(f"unknown snapshot {snapshot_id}")
    if snapshot.ingest_status != IngestStatus.STAGED.value:
        raise SnapshotNotReconcilableError(
            f"snapshot is {snapshot.ingest_status}; only STAGED snapshots can be reconciled"
        )
    return snapshot


def _staged_listing(record: InstrumentSourceRecord) -> StagedListing:
    raw = record.raw_record
    extra: list[tuple[str, str]] = []
    if raw.get("cqs_symbol"):
        extra.append((AliasType.CQS_SYMBOL.value, str(raw["cqs_symbol"])))
    if raw.get("nasdaq_symbol"):
        extra.append((AliasType.NASDAQ_SYMBOL.value, str(raw["nasdaq_symbol"])))
    return StagedListing(
        source_record_id=str(record.source_record_id),
        source_id=record.source_id,
        symbol=record.parsed_symbol or record.source_key,
        name=record.parsed_name or "",
        instrument_type=InstrumentType(record.parsed_type or InstrumentType.UNKNOWN.value),
        mic=record.parsed_exchange,
        test_issue=record.parsed_status == "TEST",
        classification_source=str(raw.get("classification_source", "unclassified")),
        classification_confidence=Decimal(str(raw.get("classification_confidence", "0"))),
        extra_symbols=tuple(extra),
        warnings=tuple(record.parser_warnings),
    )


async def _missing_streaks(session: AsyncSession) -> dict[uuid.UUID, int]:
    """Consecutive-missing count per instrument, from its LATEST status event: a pending
    observation continues the streak; anything else (or a reappearance event) resets it."""

    latest = (
        await session.execute(
            select(InstrumentStatusEvent.instrument_id, InstrumentStatusEvent.details)
            .distinct(InstrumentStatusEvent.instrument_id)
            .order_by(
                InstrumentStatusEvent.instrument_id,
                InstrumentStatusEvent.observed_at.desc(),
                # events written in one run share observed_at: a pending observation must
                # never outrank the DEACTIVATED/REAPPEARED event recorded beside it
                case(
                    (InstrumentStatusEvent.details["kind"].as_string() == KIND_MISSING_PENDING, 0),
                    else_=1,
                ).desc(),
                InstrumentStatusEvent.event_id.desc(),
            )
        )
    ).all()
    return {
        instrument_id: int(details.get("consecutive", 0))
        for instrument_id, details in latest
        if details.get("kind") == KIND_MISSING_PENDING
    }


async def _existing_listings(session: AsyncSession) -> list[ExistingListing]:
    streaks = await _missing_streaks(session)
    rows = await session.execute(
        select(InstrumentAlias, Instrument, Venue)
        .join(Instrument, Instrument.instrument_id == InstrumentAlias.instrument_id)
        .join(Venue, Venue.venue_id == InstrumentAlias.venue_id)
        .where(
            InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
            InstrumentAlias.valid_to.is_(None),
            Venue.mic.is_not(None),
        )
    )
    return [
        ExistingListing(
            instrument_id=str(inst.instrument_id),
            symbol=alias.alias_value,
            mic=str(venue.mic),
            display_name=inst.display_name,
            instrument_type=InstrumentType(inst.instrument_type),
            lifecycle_status=LifecycleStatus(inst.lifecycle_status),
            source_id=alias.source_id,
            missing_streak=streaks.get(inst.instrument_id, 0),
        )
        for alias, inst, venue in rows.all()
    ]


async def build_plan(
    factory: async_sessionmaker[AsyncSession], snapshot_ids: list[uuid.UUID]
) -> ReconciliationPlan:
    """Dry run: read-only."""

    async with factory() as session:
        listings: list[StagedListing] = []
        for snapshot_id in snapshot_ids:
            await _load_snapshot(session, snapshot_id)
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
            listings.extend(_staged_listing(record) for record in records)
        return plan_us_listings(listings, await _existing_listings(session))


async def _venue_ids(session: AsyncSession, mics: set[str], now: datetime) -> dict[str, uuid.UUID]:
    existing = (await session.execute(select(Venue).where(Venue.mic.in_(mics)))).scalars().all()
    ids = {str(v.mic): v.venue_id for v in existing}
    for mic in sorted(mics - ids.keys()):
        venue = Venue(
            mic=mic,
            name=_VENUE_NAMES.get(mic, mic),
            country_code=_VENUE_COUNTRY.get(mic),
            lifecycle_status=LifecycleStatus.ACTIVE.value,
            source_id=_DIRECTORY_SOURCE,
            source_observed_at=now,
        )
        session.add(venue)
        await session.flush()
        ids[mic] = venue.venue_id
    return ids


async def apply_plan(
    factory: async_sessionmaker[AsyncSession],
    plan: ReconciliationPlan,
    snapshot_ids: list[uuid.UUID],
    *,
    observed_at: datetime,
) -> dict[str, int]:
    """Write ``plan`` atomically and mark the snapshots RECONCILED."""

    async with factory() as session:
        snapshots = [await _load_snapshot(session, sid) for sid in snapshot_ids]
        primary_snapshot = snapshots[0].snapshot_id if snapshots else None

        mics = {c.listing.mic for c in plan.creates if c.listing.mic}
        venue_ids = await _venue_ids(session, mics, observed_at) if mics else {}

        created: dict[str, uuid.UUID] = {}
        for create in plan.creates:
            listing = create.listing
            if listing.mic is None:  # the planner never emits these; guard the invariant
                raise ValueError(f"{listing.symbol}: create without a venue")
            instrument = Instrument(
                instrument_type=listing.instrument_type.value,
                display_symbol=listing.symbol,
                display_name=listing.name,
                primary_venue_id=venue_ids[listing.mic],
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                test_instrument=listing.test_issue,
                classification_source=listing.classification_source,
                classification_confidence=listing.classification_confidence,
            )
            session.add(instrument)
            await session.flush()
            created[create.match_key] = instrument.instrument_id
            if create.supersedes_instrument_id is not None:
                old_aliases = (
                    (
                        await session.execute(
                            select(InstrumentAlias).where(
                                InstrumentAlias.instrument_id
                                == uuid.UUID(create.supersedes_instrument_id),
                                InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
                                InstrumentAlias.valid_to.is_(None),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for old_alias in old_aliases:
                    old_alias.alias_type = AliasType.FORMER_SYMBOL.value
                    old_alias.valid_to = observed_at.date()
                    old_alias.is_primary = False
            session.add(
                InstrumentAlias(
                    instrument_id=instrument.instrument_id,
                    alias_type=AliasType.LISTING_SYMBOL.value,
                    alias_value=listing.symbol,
                    normalized_alias=_SYMBOLS.normalize_for_match(listing.symbol),
                    venue_id=venue_ids[listing.mic],
                    source_id=listing.source_id,
                    is_primary=True,
                )
            )
            for alias_type, value in listing.extra_symbols:
                session.add(
                    InstrumentAlias(
                        instrument_id=instrument.instrument_id,
                        alias_type=alias_type,
                        alias_value=value,
                        normalized_alias=_SYMBOLS.normalize_for_match(value),
                        venue_id=venue_ids[listing.mic],
                        source_id=listing.source_id,
                    )
                )

        for update in plan.updates:
            target = await session.get(Instrument, uuid.UUID(update.instrument_id))
            if target is None:
                continue
            if update.new_name is not None:
                target.display_name = update.new_name
            if update.new_type is not None:
                target.instrument_type = update.new_type.value
            if update.reactivate:
                target.lifecycle_status = LifecycleStatus.ACTIVE.value

        for event in plan.status_events:
            instrument_id = (
                created[event.match_key]
                if event.instrument_id is None and event.match_key is not None
                else uuid.UUID(event.instrument_id or "")
            )
            session.add(
                InstrumentStatusEvent(
                    instrument_id=instrument_id,
                    event_type=event.event_type.value,
                    effective_at=None,  # never fabricated from a current-state snapshot
                    observed_at=observed_at,
                    source_id=snapshots[0].source_id if snapshots else _DIRECTORY_SOURCE,
                    source_snapshot_id=primary_snapshot,
                    details=event.details,
                )
            )

        source_id = snapshots[0].source_id if snapshots else _DIRECTORY_SOURCE
        for missing in plan.missing:
            session.add(
                InstrumentStatusEvent(
                    instrument_id=uuid.UUID(missing.instrument_id),
                    event_type=StatusEventType.UNKNOWN_CHANGE.value,
                    effective_at=None,
                    observed_at=observed_at,
                    source_id=source_id,
                    source_snapshot_id=primary_snapshot,
                    details={
                        "kind": KIND_MISSING_PENDING,
                        "consecutive": missing.consecutive,
                        "symbol": missing.symbol,
                        "venue": missing.mic,
                    },
                )
            )
            if missing.deactivate:
                target = await session.get(Instrument, uuid.UUID(missing.instrument_id))
                if target is not None:
                    # reversible INACTIVE, never DELISTED: absence from a directory is not proof
                    target.lifecycle_status = LifecycleStatus.INACTIVE.value
                session.add(
                    InstrumentStatusEvent(
                        instrument_id=uuid.UUID(missing.instrument_id),
                        event_type=StatusEventType.DEACTIVATED.value,
                        effective_at=None,
                        observed_at=observed_at,
                        source_id=source_id,
                        source_snapshot_id=primary_snapshot,
                        details={
                            "basis": f"missing from {missing.consecutive} consecutive snapshots",
                            "consecutive": missing.consecutive,
                        },
                    )
                )
        for instrument_key in plan.reappeared:
            session.add(
                InstrumentStatusEvent(
                    instrument_id=uuid.UUID(instrument_key),
                    event_type=StatusEventType.UNKNOWN_CHANGE.value,
                    effective_at=None,
                    observed_at=observed_at,
                    source_id=source_id,
                    source_snapshot_id=primary_snapshot,
                    details={"kind": KIND_REAPPEARED},
                )
            )

        for candidate in plan.candidates:
            session.add(
                InstrumentReconciliationCandidate(
                    old_instrument_id=uuid.UUID(candidate.old_instrument_id),
                    new_source_record_id=uuid.UUID(candidate.new_source_record_id),
                    candidate_type=candidate.candidate_type.value,
                    score=candidate.score,
                    evidence=candidate.evidence,
                    status=CandidateStatus.PENDING.value,
                )
            )

        for snapshot in snapshots:
            snapshot.ingest_status = IngestStatus.RECONCILED.value
        await session.commit()
        return plan.summary()
