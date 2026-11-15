"""ISO 10383 MIC registry -> ``venues`` (M3.2.1, M3.5.1).

Takes a STAGED ``iso_mic`` snapshot and creates/updates venue rows. The venue keeps its own
``venue_id``; the MIC is a standardized attribute, so an update never changes identity.

* the registry is authoritative for descriptive fields (name, country, LEI, ...), so it
  overwrites the placeholder names the listing directories created;
* an EXPIRED registry entry marks an existing venue INACTIVE (never deleted: instruments and
  history still point at it) and warns when instruments still use it; an expired MIC that we do
  not have is not created;
* an ACTIVE/UPDATED entry is created when missing;
* re-running the same snapshot changes nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.enums import IngestStatus, LifecycleStatus
from trading_platform.instruments.models import (
    Instrument,
    InstrumentSourceRecord,
    SourceSnapshot,
    Venue,
)
from trading_platform.instruments.reconcile_service import SnapshotNotReconcilableError
from trading_platform.instruments.sources.us_listed import ISO_MIC_SOURCE_ID

WARNING_EXPIRED_IN_USE = "VENUE_EXPIRED_IN_USE"

_FIELDS = (
    "operating_mic",
    "mic_type",
    "name",
    "legal_entity_name",
    "lei",
    "market_category",
    "acronym",
    "country_code",
    "city",
    "website",
)


@dataclass(frozen=True)
class VenueRow:
    """A registry row, or (for existing state) the same fields of a stored venue."""

    mic: str
    operating_mic: str | None
    mic_type: str | None
    name: str
    legal_entity_name: str | None
    lei: str | None
    market_category: str | None
    acronym: str | None
    country_code: str | None
    city: str | None
    website: str | None
    lifecycle_status: str


@dataclass(frozen=True)
class VenueWarning:
    code: str
    message: str


@dataclass
class VenuePlan:
    created: list[VenueRow] = field(default_factory=list)
    updated: list[VenueRow] = field(default_factory=list)
    unchanged: int = 0
    skipped_expired: int = 0
    warnings: list[VenueWarning] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        return {
            "created": len(self.created),
            "updated": len(self.updated),
            "unchanged": self.unchanged,
            "skipped_expired": self.skipped_expired,
            "expired_in_use": sum(1 for w in self.warnings if w.code == WARNING_EXPIRED_IN_USE),
        }


def _lifecycle_for(status: str) -> str:
    return LifecycleStatus.INACTIVE.value if status == "EXPIRED" else LifecycleStatus.ACTIVE.value


def plan_venue_registry(
    rows: Sequence[VenueRow],
    existing: Mapping[str, VenueRow],
    in_use: Mapping[str, int] | None = None,
) -> VenuePlan:
    """``rows`` carry ``lifecycle_status`` already derived from the registry STATUS."""

    plan = VenuePlan()
    usage = in_use or {}
    for row in rows:
        current = existing.get(row.mic)
        if current is None:
            if row.lifecycle_status == LifecycleStatus.INACTIVE.value:
                plan.skipped_expired += 1
            else:
                plan.created.append(row)
            continue
        if row == current:
            plan.unchanged += 1
            continue
        plan.updated.append(row)
        if (
            row.lifecycle_status == LifecycleStatus.INACTIVE.value
            and current.lifecycle_status != LifecycleStatus.INACTIVE.value
            and usage.get(row.mic, 0) > 0
        ):
            plan.warnings.append(
                VenueWarning(
                    WARNING_EXPIRED_IN_USE,
                    f"{row.mic} is EXPIRED in the registry but {usage[row.mic]} "
                    "instruments still list it as their primary venue",
                )
            )
    return plan


# -- database side ---------------------------------------------------------------------------
def _row_from_venue(venue: Venue) -> VenueRow:
    return VenueRow(
        mic=str(venue.mic),
        operating_mic=venue.operating_mic,
        mic_type=venue.mic_type,
        name=venue.name,
        legal_entity_name=venue.legal_entity_name,
        lei=venue.lei,
        market_category=venue.market_category,
        acronym=venue.acronym,
        country_code=venue.country_code,
        city=venue.city,
        website=venue.website,
        lifecycle_status=venue.lifecycle_status,
    )


async def _load_rows(session: AsyncSession, snapshot_id: uuid.UUID) -> list[VenueRow]:
    snapshot = await session.get(SourceSnapshot, snapshot_id)
    if snapshot is None:
        raise SnapshotNotReconcilableError(f"unknown snapshot {snapshot_id}")
    if snapshot.source_id != ISO_MIC_SOURCE_ID:
        raise SnapshotNotReconcilableError("not an ISO MIC snapshot")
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
    return [
        VenueRow(
            mic=str(r.raw_record["mic"]),
            operating_mic=r.raw_record.get("operating_mic"),
            mic_type=r.raw_record.get("mic_type"),
            name=str(r.raw_record["name"]),
            legal_entity_name=r.raw_record.get("legal_entity_name"),
            lei=r.raw_record.get("lei"),
            market_category=r.raw_record.get("market_category"),
            acronym=r.raw_record.get("acronym"),
            country_code=r.raw_record.get("country_code"),
            city=r.raw_record.get("city"),
            website=r.raw_record.get("website"),
            lifecycle_status=_lifecycle_for(str(r.raw_record["status"])),
        )
        for r in records
    ]


async def _load_state(session: AsyncSession) -> tuple[dict[str, VenueRow], dict[str, int]]:
    venues = (await session.execute(select(Venue).where(Venue.mic.is_not(None)))).scalars().all()
    existing = {str(v.mic): _row_from_venue(v) for v in venues}
    ids = {v.venue_id: str(v.mic) for v in venues}
    usage: dict[str, int] = {}
    for venue_id, count in (
        await session.execute(
            select(Instrument.primary_venue_id, func.count())
            .where(Instrument.primary_venue_id.is_not(None))
            .group_by(Instrument.primary_venue_id)
        )
    ).all():
        if venue_id in ids:
            usage[ids[venue_id]] = count
    return existing, usage


async def build_venue_plan(
    factory: async_sessionmaker[AsyncSession], snapshot_id: uuid.UUID
) -> VenuePlan:
    """Dry run: read-only."""

    async with factory() as session:
        rows = await _load_rows(session, snapshot_id)
        existing, usage = await _load_state(session)
        return plan_venue_registry(rows, existing, usage)


async def apply_venue_plan(
    factory: async_sessionmaker[AsyncSession],
    plan: VenuePlan,
    snapshot_id: uuid.UUID,
    *,
    observed_at: datetime,
) -> dict[str, int]:
    """Write the plan atomically and mark the snapshot RECONCILED."""

    async with factory() as session:
        await _load_rows(session, snapshot_id)  # re-validates STAGED in this transaction
        for row in plan.created:
            session.add(
                Venue(
                    mic=row.mic,
                    source_id=ISO_MIC_SOURCE_ID,
                    source_observed_at=observed_at,
                    **{name: getattr(row, name) for name in (*_FIELDS, "lifecycle_status")},
                )
            )
        if plan.updated:
            venues = {
                str(v.mic): v
                for v in (
                    await session.execute(
                        select(Venue).where(Venue.mic.in_([r.mic for r in plan.updated]))
                    )
                )
                .scalars()
                .all()
            }
            for row in plan.updated:
                venue = venues[row.mic]
                for name in (*_FIELDS, "lifecycle_status"):
                    setattr(venue, name, getattr(row, name))
                venue.source_id = ISO_MIC_SOURCE_ID
                venue.source_observed_at = observed_at
                venue.updated_at = observed_at
        snapshot = await session.get(SourceSnapshot, snapshot_id)
        if snapshot is not None:
            snapshot.ingest_status = IngestStatus.RECONCILED.value
        await session.commit()
        return plan.summary()
