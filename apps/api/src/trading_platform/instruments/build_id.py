"""Deterministic ``instrument_master_build_id`` (M3.10).

A build id answers "which instrument universe and symbol history did this experiment
use?". It is a SHA-256 over a canonical serialization of exactly the inputs the spec
names, in a fixed order:

* the ordered source snapshot hashes (with their parser id/version),
* the reconciliation rules version,
* the manual reconciliation decisions,
* the normalization version.

Same inputs -> same id, on any machine; any change to any input -> a different id.
Wall-clock times and random UUIDs are deliberately NOT part of it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import CandidateStatus, IngestStatus
from trading_platform.instruments.models import (
    InstrumentReconciliationCandidate,
    SourceSnapshot,
)

RECONCILIATION_RULES_VERSION = "1"
NORMALIZATION_VERSION = "1"


@dataclass(frozen=True)
class SnapshotInput:
    source_id: str
    content_sha256: str
    parser_id: str
    parser_version: str


@dataclass(frozen=True)
class DecisionInput:
    candidate_type: str
    status: str
    old_symbol: str
    new_symbol: str


def compute_build_id(
    snapshots: list[SnapshotInput],
    decisions: list[DecisionInput],
    *,
    reconciliation_rules_version: str = RECONCILIATION_RULES_VERSION,
    normalization_version: str = NORMALIZATION_VERSION,
) -> str:
    """``snapshots`` order is significant (it is the application order); decisions are
    order-independent and are sorted here."""

    document = {
        "snapshots": [
            [s.source_id, s.content_sha256, s.parser_id, s.parser_version] for s in snapshots
        ],
        "reconciliation_rules_version": reconciliation_rules_version,
        "decisions": sorted(
            [d.candidate_type, d.status, d.old_symbol, d.new_symbol] for d in decisions
        ),
        "normalization_version": normalization_version,
    }
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "imb_" + hashlib.sha256(canonical.encode("ascii")).hexdigest()[:32]


async def current_build_id(session: AsyncSession) -> str:
    snapshots = (
        (
            await session.execute(
                select(SourceSnapshot)
                .where(SourceSnapshot.ingest_status == IngestStatus.RECONCILED.value)
                .order_by(SourceSnapshot.retrieved_at, SourceSnapshot.content_sha256)
            )
        )
        .scalars()
        .all()
    )
    candidates = (
        (
            await session.execute(
                select(InstrumentReconciliationCandidate).where(
                    InstrumentReconciliationCandidate.status != CandidateStatus.PENDING.value
                )
            )
        )
        .scalars()
        .all()
    )
    return compute_build_id(
        [
            SnapshotInput(s.source_id, s.content_sha256, s.parser_id, s.parser_version)
            for s in snapshots
        ],
        [
            DecisionInput(
                c.candidate_type,
                c.status,
                str(c.evidence.get("old_symbol", "")),
                str(c.evidence.get("new_symbol", "")),
            )
            for c in candidates
        ],
    )
