"""DB-backed snapshot ingestion (M3.7.1).

Order matters and is deliberate:

1. raw bytes are stored (append-only, hashed) BEFORE any interpretation and with
   no database transaction open;
2. the body is analysed against the anomaly gates;
3. ONE short transaction records the snapshot and, only when every gate passes,
   its staging rows.

A failed gate leaves a ``REJECTED`` snapshot (with the reasons) and NO staging
rows, so a bad file can never feed reconciliation (M3.7.3). Re-importing bytes
identical to an already accepted snapshot is a no-op that returns the existing
snapshot (idempotent; M3.16 "re-importing the same file is idempotent").
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.anomaly import (
    AnomalyReport,
    AnomalyThresholds,
    SnapshotFacts,
    evaluate_anomaly_gates,
)
from trading_platform.instruments.enums import IngestStatus
from trading_platform.instruments.models import InstrumentSourceRecord, SourceSnapshot
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import (
    PARSER_VERSIONS,
    analyze_snapshot,
    parser_id_for,
    stage_snapshot,
)

_ACCEPTED = (IngestStatus.STAGED.value, IngestStatus.RECONCILED.value)


class ImportOutcome(StrEnum):
    STAGED = "STAGED"
    REJECTED = "REJECTED"
    UNCHANGED = "UNCHANGED"


@dataclass(frozen=True)
class ImportResult:
    outcome: ImportOutcome
    snapshot_id: str
    record_count: int
    report: AnomalyReport | None = None


async def import_snapshot(
    factory: async_sessionmaker[AsyncSession],
    store: SnapshotStore,
    source_id: str,
    snapshot: RawSnapshot,
    thresholds: AnomalyThresholds | None = None,
) -> ImportResult:
    if snapshot.source_id != source_id:
        raise ValueError("snapshot.source_id does not match the requested source")
    parser_id = parser_id_for(source_id)
    stored = store.store(snapshot)  # file I/O first, no DB transaction open

    async with factory() as session:
        duplicate = (
            (
                await session.execute(
                    select(SourceSnapshot).where(
                        SourceSnapshot.source_id == source_id,
                        SourceSnapshot.content_sha256 == stored.content_sha256,
                        SourceSnapshot.ingest_status.in_(_ACCEPTED),
                    )
                )
            )
            .scalars()
            .first()
        )
        if duplicate is not None:
            return ImportResult(
                ImportOutcome.UNCHANGED, str(duplicate.snapshot_id), duplicate.record_count or 0
            )

        previous = (
            await session.execute(
                select(SourceSnapshot.record_count)
                .where(
                    SourceSnapshot.source_id == source_id,
                    SourceSnapshot.ingest_status.in_(_ACCEPTED),
                )
                .order_by(SourceSnapshot.retrieved_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        base = analyze_snapshot(source_id, snapshot)
        facts = SnapshotFacts(
            record_count=base.record_count,
            total_rows=base.total_rows,
            unparsable_rows=base.unparsable_rows,
            header_ok=base.header_ok,
            body_is_data=base.body_is_data,
            symbols_all_bad=base.symbols_all_bad,
            required_fields_present=base.required_fields_present,
            previous_record_count=previous,
        )
        report = evaluate_anomaly_gates(facts, thresholds)

        row = SourceSnapshot(
            source_id=source_id,
            source_uri=snapshot.source_uri,
            retrieved_at=snapshot.retrieved_at,
            source_created_at=snapshot.source_created_at,
            effective_date=date.fromisoformat(snapshot.effective_date)
            if snapshot.effective_date
            else None,
            content_sha256=stored.content_sha256,
            byte_length=stored.byte_length,
            storage_path=stored.storage_path,
            http_etag=snapshot.http_etag,
            http_last_modified=snapshot.http_last_modified,
            parser_id=parser_id,
            parser_version=PARSER_VERSIONS[source_id],
            ingest_status=IngestStatus.FETCHED.value,
            record_count=facts.record_count,
        )
        session.add(row)

        if report.blocked:
            row.ingest_status = IngestStatus.REJECTED.value
            row.error_summary = report.summary()
            await session.commit()
            return ImportResult(ImportOutcome.REJECTED, str(row.snapshot_id), 0, report)

        await session.flush()
        for record in stage_snapshot(source_id, snapshot):
            session.add(
                InstrumentSourceRecord(
                    snapshot_id=row.snapshot_id,
                    source_id=record.source_id,
                    source_key=record.source_key,
                    raw_record=dict(record.raw_record),
                    parsed_symbol=record.parsed_symbol,
                    parsed_name=record.parsed_name,
                    parsed_type=record.parsed_type,
                    parsed_exchange=record.parsed_exchange,
                    parsed_status=record.parsed_status,
                    parser_warnings=list(record.parser_warnings),
                )
            )
        row.ingest_status = IngestStatus.STAGED.value
        await session.commit()
        return ImportResult(ImportOutcome.STAGED, str(row.snapshot_id), facts.record_count, report)
