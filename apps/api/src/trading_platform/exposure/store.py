"""Writing public records: add what is new, never change what was saved."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.geometry import Area, IntensityGrid
from trading_platform.data_sources.providers.epa.facilities import PARSER_VERSION, Facility
from trading_platform.exposure.models import (
    EventVersionRow,
    ExposureEventRow,
    FacilityOwnerRow,
    FacilityRow,
    FacilitySnapshotRow,
    FootprintRow,
    SourceCheckRow,
)
from trading_platform.exposure.policy import EPA
from trading_platform.news.entity_resolver import normalize

_CHUNK = 2000


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _canonical(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, default=str, ensure_ascii=True).encode())


def records_hash(facilities: Sequence[Facility]) -> str:
    """The same rows in another order, or with other whitespace in the file, are the same data."""

    return _canonical(
        [
            [f.facility_id, f.name, f.city, f.state, f.latitude, f.longitude, f.naics_code]
            + [f.parent_text]
            for f in sorted(facilities, key=lambda f: f.facility_id)
        ]
    )


async def save_facilities(
    session: AsyncSession,
    *,
    year: int,
    url: str,
    content: bytes,
    facilities: Sequence[Facility],
    now: datetime,
) -> bool:
    """True when this is new or changed data."""

    records = records_hash(facilities)
    latest = await session.scalar(
        select(FacilitySnapshotRow.records_sha256)
        .where(FacilitySnapshotRow.reporting_year == year)
        .order_by(FacilitySnapshotRow.observed_at.desc())
        .limit(1)
    )
    if latest == records:
        return False
    snapshot_id = uuid.uuid4()
    session.add(
        FacilitySnapshotRow(
            snapshot_id=snapshot_id,
            source_id=EPA,
            reporting_year=year,
            source_url=url,
            content_sha256=sha256(content),
            records_sha256=records,
            parser_version=PARSER_VERSION,
            row_count=len(facilities),
            observed_at=now,
        )
    )
    await session.flush()
    rows = [
        {
            "snapshot_id": snapshot_id,
            "facility_id": f.facility_id,
            "name": f.name,
            "city": f.city,
            "state": f.state,
            "latitude": f.latitude,
            "longitude": f.longitude,
            "naics_code": f.naics_code,
            "parent_text": f.parent_text,
            "owner_note": f.owner_note.value if f.owner_note else None,
        }
        for f in facilities
    ]
    owners = [
        {
            "snapshot_id": snapshot_id,
            "facility_id": f.facility_id,
            "position": position,
            "name": owner.name,
            "normalized_name": normalize(owner.name),
            "share": owner.share,
        }
        for f in facilities
        for position, owner in enumerate(f.owners)
    ]
    for start in range(0, len(rows), _CHUNK):
        await session.execute(insert(FacilityRow), rows[start : start + _CHUNK])
    for start in range(0, len(owners), _CHUNK):
        await session.execute(insert(FacilityOwnerRow), owners[start : start + _CHUNK])
    return True


async def save_event(
    session: AsyncSession,
    *,
    kind: str,
    source_id: str,
    source_event_id: str,
    started_at: datetime,
    title: str,
    details: dict[str, Any],
    source_updated_at: datetime,
    now: datetime,
    latitude: float | None = None,
    longitude: float | None = None,
    ends_at: datetime | None = None,
    source_message_id: str | None = None,
) -> uuid.UUID:
    """The event's ID. A new version is written only when the source's answer changed."""

    await session.execute(
        pg_insert(ExposureEventRow)
        .values(
            event_id=uuid.uuid4(),
            kind=kind,
            source_id=source_id,
            source_event_id=source_event_id,
            started_at=started_at,
            first_observed_at=now,
        )
        .on_conflict_do_nothing(index_elements=["source_id", "source_event_id"])
    )
    # the row lock keeps a poll and a replay of the same event from both writing a version
    event = (
        await session.execute(
            select(ExposureEventRow)
            .where(
                ExposureEventRow.source_id == source_id,
                ExposureEventRow.source_event_id == source_event_id,
            )
            .with_for_update()
        )
    ).scalar_one()
    content = _canonical([title, latitude, longitude, ends_at, details, source_message_id])
    latest = await session.scalar(
        select(EventVersionRow.content_sha256)
        .where(EventVersionRow.event_id == event.event_id)
        .order_by(EventVersionRow.source_updated_at.desc(), EventVersionRow.observed_at.desc())
        .limit(1)
    )
    if latest != content:
        session.add(
            EventVersionRow(
                event_id=event.event_id,
                source_message_id=source_message_id,
                title=title,
                latitude=latitude,
                longitude=longitude,
                ends_at=ends_at,
                details=details,
                content_sha256=content,
                source_updated_at=source_updated_at,
                observed_at=now,
            )
        )
        await session.flush()
    return event.event_id


async def event_of_messages(session: AsyncSession, message_ids: Sequence[str]) -> str | None:
    """The source event ID of the alert that one of these messages belongs to."""

    if not message_ids:
        return None
    found: str | None = await session.scalar(
        select(ExposureEventRow.source_event_id)
        .join(EventVersionRow, EventVersionRow.event_id == ExposureEventRow.event_id)
        .where(EventVersionRow.source_message_id.in_(message_ids))
        .order_by(ExposureEventRow.first_observed_at)
        .limit(1)
    )
    return found


async def has_footprint(
    session: AsyncSession, event_id: uuid.UUID, product_id: str, source_updated_at: datetime
) -> bool:
    found = await session.scalar(
        select(FootprintRow.footprint_id).where(
            FootprintRow.event_id == event_id,
            FootprintRow.product_id == product_id,
            FootprintRow.source_updated_at == source_updated_at,
        )
    )
    return found is not None


async def save_footprint(
    session: AsyncSession,
    *,
    event_id: uuid.UUID,
    kind: str,
    product_id: str,
    source_updated_at: datetime,
    parser_version: str,
    now: datetime,
    product_version: str | None = None,
    review_status: str | None = None,
    weight: int = 0,
    source_url: str | None = None,
    content_sha256: str | None = None,
    skipped_reason: str | None = None,
    grid: IntensityGrid | None = None,
    areas: Sequence[Area] | None = None,
) -> None:
    await session.execute(
        pg_insert(FootprintRow)
        .values(
            footprint_id=uuid.uuid4(),
            event_id=event_id,
            kind=kind,
            product_id=product_id,
            product_version=product_version,
            review_status=review_status,
            weight=weight,
            source_updated_at=source_updated_at,
            observed_at=now,
            source_url=source_url,
            content_sha256=content_sha256,
            parser_version=parser_version,
            skipped_reason=skipped_reason,
            grid_spec=grid.spec() if grid else None,
            grid=grid.pack() if grid else None,
            areas=None
            if areas is None
            else [{"value": area.value, "rings": area.rings} for area in areas],
        )
        .on_conflict_do_nothing(index_elements=["event_id", "product_id", "source_updated_at"])
    )


async def record_check(
    session: AsyncSession,
    source_id: str,
    *,
    now: datetime,
    error: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    row = await session.get(SourceCheckRow, source_id)
    if row is None:
        row = SourceCheckRow(source_id=source_id, details={})
        session.add(row)
    row.last_attempt_at = now
    row.last_error = error
    if error is None:
        row.last_success_at = now
        row.details = details or {}
