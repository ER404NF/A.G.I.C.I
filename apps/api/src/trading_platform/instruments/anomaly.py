"""Fail-safe anomaly gates (M3.7.3).

"Abort automatic reconciliation if any of these occur unless explicitly
reviewed." The purpose is to stop an error page or a truncated file from being
read as a mass delisting. Thresholds are project defaults (configurable in
``config/instrument_master.yaml``), not external standards.

The gates are a pure function of facts about a candidate snapshot; they decide
nothing about the database. ``evaluate_anomaly_gates`` returns EVERY tripped
gate, so a report can show all reasons at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class AnomalyGate(StrEnum):
    SCHEMA_MISMATCH = "SCHEMA_MISMATCH"
    NOT_A_DATA_FILE = "NOT_A_DATA_FILE"
    RECORD_COUNT_DROP = "RECORD_COUNT_DROP"
    UNPARSABLE_ROWS = "UNPARSABLE_ROWS"
    SYMBOLS_CORRUPTED = "SYMBOLS_CORRUPTED"
    REQUIRED_FIELD_MISSING = "REQUIRED_FIELD_MISSING"
    EMPTY_SNAPSHOT = "EMPTY_SNAPSHOT"


@dataclass(frozen=True)
class AnomalyThresholds:
    """Project defaults from M3.7.3."""

    max_record_count_drop: float = 0.20
    max_unparsable_ratio: float = 0.05
    # a snapshot smaller than this is never trusted as a *full* directory
    min_records: int = 1

    def __post_init__(self) -> None:
        if not 0 < self.max_record_count_drop <= 1:
            raise ValueError("max_record_count_drop must be in (0, 1]")
        if not 0 < self.max_unparsable_ratio <= 1:
            raise ValueError("max_unparsable_ratio must be in (0, 1]")


@dataclass(frozen=True)
class SnapshotFacts:
    """Everything the gates need to know, computed by the parse/validate step."""

    record_count: int
    total_rows: int
    unparsable_rows: int
    header_ok: bool = True
    body_is_data: bool = True
    symbols_all_bad: bool = False
    required_fields_present: bool = True
    previous_record_count: int | None = None


@dataclass(frozen=True)
class AnomalyReport:
    tripped: tuple[tuple[AnomalyGate, str], ...]

    @property
    def blocked(self) -> bool:
        return bool(self.tripped)

    @property
    def gates(self) -> frozenset[AnomalyGate]:
        return frozenset(gate for gate, _ in self.tripped)

    def summary(self) -> str:
        return "; ".join(f"{gate.value}: {reason}" for gate, reason in self.tripped)


def evaluate_anomaly_gates(
    facts: SnapshotFacts, thresholds: AnomalyThresholds | None = None
) -> AnomalyReport:
    limits = thresholds or AnomalyThresholds()
    tripped: list[tuple[AnomalyGate, str]] = []

    if not facts.body_is_data:
        tripped.append((AnomalyGate.NOT_A_DATA_FILE, "body is not the expected data file"))
    if not facts.header_ok:
        tripped.append((AnomalyGate.SCHEMA_MISMATCH, "expected header/schema is missing"))
    if not facts.required_fields_present:
        tripped.append((AnomalyGate.REQUIRED_FIELD_MISSING, "a required field disappeared"))

    if facts.record_count < limits.min_records:
        tripped.append((AnomalyGate.EMPTY_SNAPSHOT, f"only {facts.record_count} record(s)"))

    if facts.total_rows:
        ratio = facts.unparsable_rows / facts.total_rows
        if ratio > limits.max_unparsable_ratio:
            tripped.append(
                (
                    AnomalyGate.UNPARSABLE_ROWS,
                    f"{ratio:.1%} of rows unparsable (limit {limits.max_unparsable_ratio:.0%})",
                )
            )

    if facts.symbols_all_bad:
        tripped.append((AnomalyGate.SYMBOLS_CORRUPTED, "all symbols blank/lowercase/corrupted"))

    previous = facts.previous_record_count
    if previous and previous > 0 and facts.record_count < previous:
        drop = (previous - facts.record_count) / previous
        if drop > limits.max_record_count_drop:
            tripped.append(
                (
                    AnomalyGate.RECORD_COUNT_DROP,
                    f"record count fell {drop:.1%} ({previous} -> {facts.record_count}); "
                    f"limit {limits.max_record_count_drop:.0%}",
                )
            )

    return AnomalyReport(tuple(tripped))
