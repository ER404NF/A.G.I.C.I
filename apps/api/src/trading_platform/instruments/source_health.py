"""Source health model (M3.15).

Every check of a source (fetch, manual import) updates one ``source_health`` row. The row is
about the SOURCE, never the canonical master: a failing or rejected download leaves instruments,
aliases and search exactly as they were (last-known-good) and only flips the health state.

Persisted states: HEALTHY / FAILED / BLOCKED / NEVER_SYNCED. STALE (a healthy source that has
not succeeded within its window) and DISABLED (a row for a source no longer configured) are
derived when read, so time passing needs no background job.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.config import InstrumentMasterConfig
from trading_platform.instruments.enums import SourceHealthState
from trading_platform.instruments.models import SourceHealth

OUTCOME_OK = "OK"
OUTCOME_NOT_MODIFIED = "NOT_MODIFIED"
OUTCOME_FAILED = "FAILED"
OUTCOME_BLOCKED = "BLOCKED"

MANUAL_SOURCE_STALE_AFTER = timedelta(days=14)  # matches the doctor's KAP threshold
_MAX_ERROR = 500  # health detail is display text; never store a whole response body


@dataclass(frozen=True)
class HealthRow:
    state: str
    last_checked_at: datetime
    last_success_at: datetime | None


def effective_state(
    row: HealthRow | None,
    *,
    now: datetime,
    stale_after: timedelta | None,
    configured: bool = True,
) -> SourceHealthState:
    if row is None:
        return SourceHealthState.NEVER_SYNCED if configured else SourceHealthState.DISABLED
    if not configured:
        return SourceHealthState.DISABLED
    state = SourceHealthState(row.state)
    if state is SourceHealthState.HEALTHY:
        if row.last_success_at is None:
            return SourceHealthState.NEVER_SYNCED
        if stale_after is not None and now - row.last_success_at > stale_after:
            return SourceHealthState.STALE
    return state


async def record_check(
    factory: async_sessionmaker[AsyncSession],
    source_id: str,
    outcome: str,
    *,
    now: datetime,
    detail: str | None = None,
    snapshot_id: uuid.UUID | None = None,
    record_count: int | None = None,
    content_sha256: str | None = None,
    parser_version: str | None = None,
) -> None:
    """Upsert the source's row. A success clears the failure streak; a failure keeps the last
    successful snapshot facts so the UI can still say what the master was built from."""

    if outcome not in {OUTCOME_OK, OUTCOME_NOT_MODIFIED, OUTCOME_FAILED, OUTCOME_BLOCKED}:
        raise ValueError(f"unknown health outcome {outcome!r}")
    success = outcome in (OUTCOME_OK, OUTCOME_NOT_MODIFIED)
    async with factory() as session:
        row = await session.get(SourceHealth, source_id)
        if row is None:
            row = SourceHealth(source_id=source_id, state=SourceHealthState.NEVER_SYNCED.value)
            row.last_checked_at = now
            row.consecutive_failures = 0
            session.add(row)
        row.last_checked_at = now
        if success:
            row.state = SourceHealthState.HEALTHY.value
            row.last_success_at = now
            row.last_error = None
            row.consecutive_failures = 0
            if snapshot_id is not None:  # NOT_MODIFIED keeps the previous snapshot facts
                row.last_snapshot_id = snapshot_id
                row.record_count = record_count
                row.content_sha256 = content_sha256
                row.parser_version = parser_version
        else:
            row.state = (
                SourceHealthState.BLOCKED.value
                if outcome == OUTCOME_BLOCKED
                else SourceHealthState.FAILED.value
            )
            row.last_error = (detail or outcome)[:_MAX_ERROR]
            row.consecutive_failures = (row.consecutive_failures or 0) + 1
        row.updated_at = now
        await session.commit()


def stale_window(config: InstrumentMasterConfig, source_id: str) -> timedelta | None:
    source = config.sources.get(source_id)
    if source is not None:
        return timedelta(hours=source.stale_after_hours)
    if source_id in config.manual_sources:
        return MANUAL_SOURCE_STALE_AFTER
    return None


async def list_source_health(
    session: AsyncSession, config: InstrumentMasterConfig, *, now: datetime
) -> list[dict[str, Any]]:
    """One entry per configured (automated or manual) source, plus rows for sources that are no
    longer configured (DISABLED). Contains no credentials: only ids, times, counts and hashes."""

    rows: Mapping[str, SourceHealth] = {
        r.source_id: r for r in (await session.execute(select(SourceHealth))).scalars().all()
    }
    entries: list[dict[str, Any]] = []
    known = [*config.sources, *config.manual_sources]
    for source_id in [*known, *sorted(set(rows) - set(known))]:
        row = rows.get(source_id)
        configured = source_id in known
        health = effective_state(
            HealthRow(row.state, row.last_checked_at, row.last_success_at) if row else None,
            now=now,
            stale_after=stale_window(config, source_id),
            configured=configured,
        )
        entries.append(
            {
                "source_id": source_id,
                "mode": "automatic"
                if source_id in config.sources
                else ("manual" if source_id in config.manual_sources else "unconfigured"),
                "health": health.value,
                "last_success_at": row.last_success_at.isoformat()
                if row and row.last_success_at
                else None,
                "last_checked_at": row.last_checked_at.isoformat() if row else None,
                "consecutive_failures": row.consecutive_failures if row else 0,
                "last_error": row.last_error if row else None,
                "record_count": row.record_count if row else None,
                "content_sha256": row.content_sha256 if row else None,
                "parser_version": row.parser_version if row else None,
            }
        )
    return entries
