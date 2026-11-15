"""Rebuild the instrument master from stored raw snapshots (M3.10, M3.18).

Raw snapshots are append-only files with SHA-256 manifests, so the canonical tables can always
be reproduced by replaying them in the order they were retrieved. This is the recovery path for
an empty (or freshly restored) database; it deliberately REFUSES to run over an existing master
so it can never overwrite curated history (manual lifecycle decisions, approved merges).

Every file is checked against its manifest hash first; a missing or altered file is reported and
skipped, never parsed.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import Instrument, SourceSnapshot
from trading_platform.instruments.sources.base import RAW_SUBDIR, RawSnapshot, SnapshotStore

# a snapshot of a later source may depend on an earlier one taken at the same moment
_SOURCE_RANK = {
    "iso_mic": 0,
    "nasdaq_listed": 1,
    "nasdaq_other_listed": 2,
    "kap_bist_companies": 3,
    "sec_company_tickers_exchange": 4,
}


class RebuildRefusedError(Exception):
    """The database already holds an instrument master."""


@dataclass(frozen=True)
class ManifestEntry:
    source_id: str
    source_uri: str
    retrieved_at: datetime
    content_sha256: str
    storage_path: str
    http_etag: str | None
    http_last_modified: str | None
    effective_date: str | None
    source_created_at: datetime | None


@dataclass
class RebuildReport:
    replayed: int = 0
    skipped: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)
    build_id: str | None = None


def _parse_time(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def discover_manifests(
    data_root: Path, source_ids: Sequence[str] | None = None
) -> tuple[list[ManifestEntry], list[str]]:
    """Returns (entries in replay order, unreadable manifests)."""

    entries: list[ManifestEntry] = []
    problems: list[str] = []
    base = data_root / RAW_SUBDIR
    for path in sorted(base.rglob("*.manifest.json")) if base.is_dir() else []:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            entry = ManifestEntry(
                source_id=raw["source_id"],
                source_uri=raw["source_uri"],
                retrieved_at=datetime.fromisoformat(raw["retrieved_at"]),
                content_sha256=raw["content_sha256"],
                storage_path=raw["storage_path"],
                http_etag=raw.get("http_etag"),
                http_last_modified=raw.get("http_last_modified"),
                effective_date=raw.get("effective_date"),
                source_created_at=_parse_time(raw.get("source_created_at")),
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{path.name}: unreadable manifest ({type(exc).__name__})")
            continue
        if source_ids and entry.source_id not in source_ids:
            continue
        entries.append(entry)
    entries.sort(key=lambda e: (e.retrieved_at, _SOURCE_RANK.get(e.source_id, 99), e.storage_path))
    return entries, problems


async def _master_is_empty(session: AsyncSession) -> bool:
    instruments = (await session.execute(select(func.count()).select_from(Instrument))).scalar_one()
    snapshots = (
        await session.execute(select(func.count()).select_from(SourceSnapshot))
    ).scalar_one()
    return instruments == 0 and snapshots == 0


async def rebuild_from_snapshots(
    factory: async_sessionmaker[AsyncSession],
    data_root: Path,
    *,
    source_ids: Sequence[str] | None = None,
    dry_run: bool = False,
) -> RebuildReport:
    async with factory() as session:
        if not await _master_is_empty(session):
            raise RebuildRefusedError(
                "the database already has an instrument master or snapshot records; rebuild "
                "only into an empty database (e.g. after reset-local-db) so curated history "
                "is never overwritten"
            )
    store = SnapshotStore(data_root)
    entries, problems = discover_manifests(data_root, source_ids)
    report = RebuildReport(skipped=list(problems))
    for entry in entries:
        label = f"{entry.source_id} {entry.retrieved_at.isoformat()} {entry.storage_path}"
        if not store.verify(entry.storage_path, entry.content_sha256):
            report.skipped.append(f"{label}: file missing or its hash no longer matches")
            continue
        if dry_run:
            report.planned.append(label)
            continue
        snapshot = RawSnapshot(
            source_id=entry.source_id,
            source_uri=entry.source_uri,
            content=store.read(entry.storage_path),
            retrieved_at=entry.retrieved_at,
            filename=Path(entry.storage_path).name,
            http_etag=entry.http_etag,
            http_last_modified=entry.http_last_modified,
            source_created_at=entry.source_created_at,
            effective_date=entry.effective_date,
        )
        result = await refresh_from_snapshot(
            factory, store, entry.source_id, snapshot, now=entry.retrieved_at
        )
        if result.outcome == "REJECTED":
            report.rejected.append(f"{label}: {result.anomalies or 'rejected'}")
            continue
        report.replayed += 1
        report.build_id = result.build_id or report.build_id
    return report
