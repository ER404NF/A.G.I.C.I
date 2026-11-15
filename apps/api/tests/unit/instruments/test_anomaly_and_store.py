"""Anomaly gates (M3.7.3) and the append-only snapshot store (M3.5.8)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trading_platform.instruments.anomaly import (
    AnomalyGate,
    AnomalyThresholds,
    SnapshotFacts,
    evaluate_anomaly_gates,
)
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore

WHEN = datetime(2026, 9, 21, 8, 30, tzinfo=UTC)


def _facts(**kw: object) -> SnapshotFacts:
    base: dict[str, object] = {"record_count": 100, "total_rows": 100, "unparsable_rows": 0}
    base.update(kw)
    return SnapshotFacts(**base)  # type: ignore[arg-type]


def test_healthy_snapshot_passes() -> None:
    assert not evaluate_anomaly_gates(_facts(previous_record_count=100)).blocked


def test_record_drop_over_20_percent_blocks() -> None:
    report = evaluate_anomaly_gates(_facts(record_count=79, previous_record_count=100))
    assert AnomalyGate.RECORD_COUNT_DROP in report.gates
    assert not evaluate_anomaly_gates(_facts(record_count=80, previous_record_count=100)).blocked


def test_growth_never_trips_drop_gate() -> None:
    assert not evaluate_anomaly_gates(_facts(record_count=500, previous_record_count=100)).blocked


def test_unparsable_over_5_percent_blocks() -> None:
    assert AnomalyGate.UNPARSABLE_ROWS in evaluate_anomaly_gates(_facts(unparsable_rows=6)).gates
    assert not evaluate_anomaly_gates(_facts(unparsable_rows=5)).blocked


def test_every_tripped_gate_is_reported() -> None:
    report = evaluate_anomaly_gates(
        _facts(
            record_count=0,
            total_rows=10,
            unparsable_rows=10,
            header_ok=False,
            body_is_data=False,
            symbols_all_bad=True,
            required_fields_present=False,
            previous_record_count=100,
        )
    )
    assert report.gates == set(AnomalyGate)
    assert "RECORD_COUNT_DROP" in report.summary()


def test_thresholds_validated_and_configurable() -> None:
    with pytest.raises(ValueError):
        AnomalyThresholds(max_record_count_drop=0)
    with pytest.raises(ValueError):
        AnomalyThresholds(max_unparsable_ratio=1.5)
    strict = AnomalyThresholds(max_record_count_drop=0.05)
    assert evaluate_anomaly_gates(
        _facts(record_count=90, previous_record_count=100), strict
    ).blocked


def _snap(content: bytes, name: str = "nasdaqlisted.txt") -> RawSnapshot:
    return RawSnapshot(
        source_id="nasdaq_listed",
        source_uri="https://example.invalid/nasdaqlisted.txt",
        content=content,
        retrieved_at=WHEN,
        filename=name,
        http_etag='"abc"',
    )


def test_store_writes_raw_bytes_and_manifest(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    stored = store.store(_snap(b"hello"))
    assert stored.storage_path == "raw/instrument_master/nasdaq_listed/2026/09/21/nasdaqlisted.txt"
    assert store.read(stored.storage_path) == b"hello"
    assert store.verify(stored.storage_path, stored.content_sha256)
    manifest = json.loads((tmp_path / stored.manifest_path).read_text(encoding="utf-8"))
    assert manifest["content_sha256"] == stored.content_sha256
    assert manifest["byte_length"] == 5
    assert manifest["http_etag"] == '"abc"'


def test_identical_bytes_are_reused_not_rewritten(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    first = store.store(_snap(b"same"))
    second = store.store(_snap(b"same"))
    assert first.storage_path == second.storage_path


def test_different_bytes_same_name_never_overwrite(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    first = store.store(_snap(b"one"))
    second = store.store(_snap(b"two"))
    assert first.storage_path != second.storage_path
    assert store.read(first.storage_path) == b"one"
    assert store.read(second.storage_path) == b"two"


def test_verify_detects_tampering(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    stored = store.store(_snap(b"original"))
    (tmp_path / stored.storage_path).write_bytes(b"tampered")
    assert not store.verify(stored.storage_path, stored.content_sha256)
    assert not store.verify("raw/missing.txt", stored.content_sha256)


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b", "../x"])
def test_unsafe_filenames_rejected(name: str) -> None:
    with pytest.raises(ValueError):
        _snap(b"x", name)


def test_naive_retrieved_at_rejected() -> None:
    with pytest.raises(ValueError):
        RawSnapshot("s", "u", b"x", datetime(2026, 1, 1), "f.txt")
