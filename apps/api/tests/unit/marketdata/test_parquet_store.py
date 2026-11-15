"""Parquet layout, atomic idempotent writes, compaction, fsck and DuckDB reads (M4.55-M4.65)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, make_bar
from trading_platform.marketdata.enums import AdjustmentMode
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import (
    BAR_SCHEMA,
    HistoricalBarStore,
    StoreError,
    instrument_bucket,
    market_data_build_id,
    partition_dir,
)

END = T0 + 60 * MIN


def _bars(count: int = 10, instrument: uuid.UUID = INSTRUMENT, **kw: object) -> list:  # type: ignore[type-arg]
    return [make_bar(T0 + i * MIN, instrument_id=instrument, **kw) for i in range(count)]


def _read(store: HistoricalBarStore, instrument: uuid.UUID = INSTRUMENT, **kw: object) -> list:  # type: ignore[type-arg]
    params: dict[str, object] = {
        "provider_id": "alpaca",
        "feed_id": "iex",
        "timeframe_seconds": 60,
        "instrument_id": instrument,
        "start_ns": T0,
        "end_ns": END,
    }
    params.update(kw)
    return store.read_bars(**params)  # type: ignore[arg-type]


def test_the_layout_is_hive_partitioned_with_a_bounded_hash_bucket(tmp_path: Path) -> None:
    entries = HistoricalBarStore(tmp_path).write_bars(_bars())
    assert len(entries) == 1
    bucket = instrument_bucket(INSTRUMENT)
    assert len(bucket) == 2 and int(bucket, 16) < 64
    assert entries[0].partition_path == (
        f"provider=alpaca/feed=iex/timeframe=60/year=2023/month=11/bucket={bucket}"
    )
    assert entries[0].file_path.startswith(entries[0].partition_path + "/part-")
    assert (tmp_path / entries[0].file_path).is_file()
    assert instrument_bucket(INSTRUMENT) == bucket  # stable


def test_write_then_read_round_trips_exact_decimals_and_every_field(tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    original = _bars(5, open=Decimal("10.123456789012345678"), low=Decimal("9.000000000000000001"))
    store.write_bars(original)
    read = _read(store)
    assert read == sorted(original, key=lambda b: b.bar_start_ns)
    assert read[0].open == Decimal("10.123456789012345678")  # no float, no rounding


def test_reads_are_half_open_and_filtered_by_series_and_instrument(tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    other = uuid.UUID(int=2)
    store.write_bars(
        [
            *_bars(10),
            *_bars(10, instrument=other),
            *_bars(3, feed_id="sip"),
            *_bars(3, adjustment_mode=AdjustmentMode.SPLIT_ADJUSTED),
        ]
    )
    window = _read(store, start_ns=T0 + 2 * MIN, end_ns=T0 + 5 * MIN)
    assert [b.bar_start_ns for b in window] == [T0 + 2 * MIN, T0 + 3 * MIN, T0 + 4 * MIN]
    assert all(b.instrument_id == INSTRUMENT and b.feed_id == "iex" for b in window)
    assert {b.adjustment_mode for b in _read(store)} == {AdjustmentMode.RAW}
    assert [b.feed_id for b in _read(store, feed_id="sip")] == ["sip"] * 3
    assert _read(store, timeframe_seconds=300) == []


def test_reading_an_empty_store_is_empty_not_an_error(tmp_path: Path) -> None:
    assert _read(HistoricalBarStore(tmp_path / "nothing")) == []


def test_retrying_the_same_write_publishes_the_same_file_no_duplicates(tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    first = store.write_bars(_bars())
    again = store.write_bars(_bars())
    assert [e.file_path for e in first] == [e.file_path for e in again]
    assert first[0].content_sha256 == again[0].content_sha256
    assert len(list(tmp_path.rglob("*.parquet"))) == 1
    assert len(_read(store)) == 10
    assert not list((tmp_path / ".tmp").glob("*"))  # nothing left behind


def test_the_highest_revision_wins_in_a_batch_and_across_files(tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    v1 = make_bar(T0)
    v2 = replace(v1, revision=2, close=Decimal("11.5"), last_observed_at_ns=T0 + 5)
    store.write_bars([v1, v2, v1])  # same batch: only v2 is written
    store.write_bars([replace(v1, revision=3, close=Decimal("10.5"))])  # a later revision
    (only,) = _read(store, end_ns=T0 + MIN)
    assert only.revision == 3 and only.close == Decimal("10.5")
    stale_late = replace(v1, revision=1)  # an old revision arriving late cannot roll back
    store.write_bars([stale_late])
    assert _read(store, end_ns=T0 + MIN)[0].revision == 3


def test_a_value_that_cannot_be_stored_exactly_is_rejected_not_rounded(tmp_path: Path) -> None:
    too_precise = make_bar(open=Decimal("10.0000000000000000001"), low=Decimal(9))  # 19 places
    with pytest.raises(StoreError):
        HistoricalBarStore(tmp_path).write_bars([too_precise])
    assert not list(tmp_path.rglob("*.parquet"))


def test_bars_spanning_months_and_buckets_go_to_separate_partitions(tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    later = T0 + 40 * 24 * 3600 * NS_PER_SECOND
    entries = store.write_bars([make_bar(T0), make_bar(later)])
    assert len({e.partition_path for e in entries}) == 2
    assert partition_dir(make_bar(T0)) != partition_dir(make_bar(later))


def test_compaction_merges_fragments_dedupes_and_is_idempotent(tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    fragments = [store.write_bars(_bars(3))[0]]
    fragments.append(store.write_bars([make_bar(T0 + 3 * MIN)])[0])
    fragments.append(store.write_bars([replace(make_bar(T0), revision=2)])[0])
    directory = fragments[0].partition_path
    assert len(list((tmp_path / directory).glob("*.parquet"))) == 3

    entry = store.compact_partition(directory)
    assert entry is not None and entry.row_count == 4  # 4 distinct minutes, revision 2 kept
    assert [p.name for p in (tmp_path / directory).glob("*.parquet")] == [
        Path(entry.file_path).name
    ]
    assert [(b.bar_start_ns, b.revision) for b in _read(store, end_ns=T0 + 10 * MIN)] == [
        (T0, 2),
        (T0 + MIN, 1),
        (T0 + 2 * MIN, 1),
        (T0 + 3 * MIN, 1),
    ]
    again = store.compact_partition(directory)
    assert again == entry  # nothing changes on a second run
    assert (
        store.compact_partition("provider=none/feed=x/timeframe=60/year=2000/month=01/bucket=00")
        is None
    )


def test_fsck_finds_every_kind_of_damage(tmp_path: Path) -> None:
    store = HistoricalBarStore(tmp_path)
    entries = store.write_bars(_bars(3))
    assert store.fsck(entries) == []

    # unregistered file (an orphan) + temp leftover
    later = T0 + 40 * 24 * 3600 * NS_PER_SECOND
    orphan = store.write_bars([make_bar(later)])[0]
    (tmp_path / ".tmp").mkdir(exist_ok=True)
    (tmp_path / ".tmp" / "abandoned.parquet").write_bytes(b"x")
    kinds = sorted(i.kind for i in store.fsck(entries))
    assert kinds == ["TEMP_LEFTOVER", "UNREGISTERED"]
    assert store.clean_temp() == 1

    # registered file missing
    (tmp_path / orphan.file_path).unlink()
    assert [i.kind for i in store.fsck([*entries, orphan])] == ["MISSING"]

    # bit-rot: the hash no longer matches
    target = tmp_path / entries[0].file_path
    target.write_bytes(target.read_bytes() + b"rot")
    assert [i.kind for i in store.fsck(entries)] == ["HASH_MISMATCH"]


def test_fsck_reports_a_corrupt_footer_and_a_schema_mismatch(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    store = HistoricalBarStore(tmp_path)
    (entry,) = store.write_bars(_bars(3))
    path = tmp_path / entry.file_path

    # a garbage file whose hash the manifest DOES record: hashes agree, the footer is corrupt
    path.write_bytes(b"not parquet at all")
    from trading_platform.marketdata.parquet_store import _sha256_file

    corrupt = replace(entry, content_sha256=_sha256_file(path))
    assert [i.kind for i in store.fsck([corrupt])] == ["CORRUPT"]

    # a valid Parquet file with the wrong schema
    pq.write_table(pa.table({"x": [1, 2, 3]}), path)
    wrong = replace(entry, content_sha256=_sha256_file(path), row_count=3)
    assert [i.kind for i in store.fsck([wrong])] == ["SCHEMA_MISMATCH"]
    assert BAR_SCHEMA.names[0] == "instrument_id"


def test_the_build_id_changes_with_any_input() -> None:
    base: dict[str, object] = {
        "provider_id": "alpaca",
        "feed_id": "iex",
        "file_hashes": ["a" * 64, "b" * 64],
        "normalization_version": "1",
        "adjustment_mode": AdjustmentMode.RAW,
        "aggregation_version": "1",
        "revision_policy": "highest",
    }
    build = market_data_build_id(**base)  # type: ignore[arg-type]
    assert build.startswith("mdb_") and build == market_data_build_id(**base)  # type: ignore[arg-type]
    reordered = {**base, "file_hashes": ["b" * 64, "a" * 64, "a" * 64]}
    assert market_data_build_id(**reordered) == build  # type: ignore[arg-type]
    for change in (
        {"provider_id": "coinbase"},
        {"feed_id": "sip"},
        {"file_hashes": ["a" * 64, "c" * 64]},
        {"normalization_version": "2"},
        {"adjustment_mode": AdjustmentMode.SPLIT_ADJUSTED},
        {"aggregation_version": "2"},
        {"revision_policy": "first"},
    ):
        assert market_data_build_id(**{**base, **change}) != build  # type: ignore[arg-type]
