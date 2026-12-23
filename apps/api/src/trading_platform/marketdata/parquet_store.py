"""Parquet storage for canonical bars (M4.51-M4.58, M4.63-M4.65, M4.90).

Layout (M4.55) under ``<root>`` (``data/parquet/market_data/bars`` by convention)::

    provider=alpaca/feed=iex/timeframe=60/year=2026/month=09/bucket=2f/part-<sha16>.parquet

``bucket`` is a stable hash of the instrument id (64 buckets) so partition cardinality is bounded
instead of one folder per symbol. Rows are sorted by ``(instrument_id, bar_start_ns)``.

Writes are atomic and idempotent: the file is written under ``<root>/.tmp``, read back and
validated (row count, key range, schema), hashed, and only then ``os.replace``d to a
CONTENT-ADDRESSED name, so retrying an equivalent write produces the very same file and never a
duplicate. Nothing here talks to PostgreSQL: it returns manifest entries for the caller to
register (M4.59), and ``fsck`` compares the tree against the manifest entries it is given.

Money and volume are ``decimal128(38,18)``; a value that cannot be represented exactly is
REJECTED rather than rounded. Reading uses DuckDB over the hive-partitioned tree (M4.58); feature
code goes through ``HistoricalBarStore`` and never writes its own SQL.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from trading_platform.marketdata.dedup import latest_bar_revisions
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import MarketBar
from trading_platform.marketdata.session_memory import assert_storable

SCHEMA_VERSION = 1
BUCKET_COUNT = 64
TMP_DIRNAME = ".tmp"
BARS_SUBPATH = ("parquet", "market_data", "bars")  # under the data root
_DEC = pa.decimal128(38, 18)

BAR_SCHEMA = pa.schema(
    [
        pa.field("instrument_id", pa.string(), nullable=False),
        pa.field("provider_id", pa.string(), nullable=False),
        pa.field("feed_id", pa.string(), nullable=False),
        pa.field("quality", pa.string(), nullable=False),
        pa.field("timeframe_seconds", pa.int32(), nullable=False),
        pa.field("bar_start_ns", pa.int64(), nullable=False),
        pa.field("bar_end_ns", pa.int64(), nullable=False),
        pa.field("open", _DEC, nullable=False),
        pa.field("high", _DEC, nullable=False),
        pa.field("low", _DEC, nullable=False),
        pa.field("close", _DEC, nullable=False),
        pa.field("volume", _DEC, nullable=False),
        pa.field("vwap", _DEC, nullable=True),
        pa.field("trade_count", pa.int64(), nullable=True),
        pa.field("adjustment_mode", pa.string(), nullable=False),
        pa.field("aggregation_origin", pa.string(), nullable=False),
        pa.field("session_kind", pa.string(), nullable=False),
        pa.field("revision", pa.int32(), nullable=False),
        pa.field("settlement_state", pa.string(), nullable=False),
        pa.field("received_at_ns", pa.int64(), nullable=False),
        pa.field("last_observed_at_ns", pa.int64(), nullable=False),
    ]
)
_COLUMNS = BAR_SCHEMA.names
_SELECT_BARS = (
    "SELECT " + ", ".join(_COLUMNS) + " "
    "FROM read_parquet(?, hive_partitioning = true, hive_types_autocast = false) "
    "WHERE provider = ? AND feed = ? AND timeframe = ? AND bucket = ? "
    "AND instrument_id = ? AND adjustment_mode = ? "
    "AND bar_start_ns >= ? AND bar_start_ns < ? ORDER BY bar_start_ns, revision"
)


class StoreError(Exception):
    """A write could not be validated, or a read found unusable data."""


@dataclass(frozen=True)
class FileManifestEntry:
    """What ``market_data_files`` records for one published file (M4.59)."""

    data_kind: str
    provider_id: str
    feed_id: str
    timeframe_seconds: int
    partition_path: str  # relative to the store root
    file_path: str  # relative to the store root, forward slashes
    content_sha256: str
    row_count: int
    min_event_ns: int
    max_event_ns: int
    schema_version: int


@dataclass(frozen=True)
class FsckIssue:
    kind: str  # MISSING | UNREGISTERED | HASH_MISMATCH | SCHEMA_MISMATCH | CORRUPT | TEMP_LEFTOVER
    path: str
    detail: str = ""


def instrument_bucket(instrument_id: uuid.UUID) -> str:
    digest = hashlib.sha256(instrument_id.bytes).digest()
    return f"{int.from_bytes(digest[:2], 'big') % BUCKET_COUNT:02x}"


def partition_dir(bar: MarketBar) -> str:
    when = datetime.fromtimestamp(bar.bar_start_ns / 1_000_000_000, tz=UTC)
    return (
        f"provider={bar.provider_id}/feed={bar.feed_id}/timeframe={bar.timeframe_seconds}/"
        f"year={when:%Y}/month={when:%m}/bucket={instrument_bucket(bar.instrument_id)}"
    )


def _row(bar: MarketBar) -> dict[str, Any]:
    return {
        "instrument_id": str(bar.instrument_id),
        "provider_id": bar.provider_id,
        "feed_id": bar.feed_id,
        "quality": bar.quality.value,
        "timeframe_seconds": bar.timeframe_seconds,
        "bar_start_ns": bar.bar_start_ns,
        "bar_end_ns": bar.bar_end_ns,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
        "vwap": bar.vwap,
        "trade_count": bar.trade_count,
        "adjustment_mode": bar.adjustment_mode.value,
        "aggregation_origin": bar.aggregation_origin.value,
        "session_kind": bar.session_kind.value,
        "revision": bar.revision,
        "settlement_state": bar.settlement_state.value,
        "received_at_ns": bar.received_at_ns,
        "last_observed_at_ns": bar.last_observed_at_ns,
    }


def storage_problem(bar: MarketBar) -> str | None:
    """Why this ONE bar cannot be stored exactly, or None when it can. The store refuses a bar it
    would have to round; the live writer asks first, so one such bar is set aside and counted
    instead of making every bar behind it wait for a retry that can never succeed."""

    try:
        pa.Table.from_pylist([_row(bar)], schema=BAR_SCHEMA)
    except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError) as exc:
        return str(exc)[:200]
    return None


def _table(bars: Sequence[MarketBar]) -> pa.Table:
    ordered = sorted(bars, key=lambda b: (str(b.instrument_id), b.bar_start_ns, b.revision))
    try:
        return pa.Table.from_pylist([_row(b) for b in ordered], schema=BAR_SCHEMA)
    except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError) as exc:
        # e.g. a price with more than 18 fractional digits: never rounded silently
        raise StoreError(f"bars cannot be stored exactly: {exc}") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class HistoricalBarStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return self._root

    # -- writing -----------------------------------------------------------------------------
    def write_bars(self, bars: Iterable[MarketBar]) -> list[FileManifestEntry]:
        """Publish ``bars`` (one file per partition). Within the batch only the highest
        revision of each logical bar is kept. Returns the manifest entries to register."""

        latest = list(latest_bar_revisions(bars).values())
        groups: dict[str, list[MarketBar]] = defaultdict(list)
        for bar in latest:
            groups[partition_dir(bar)].append(bar)
        return [self._publish(directory, group) for directory, group in sorted(groups.items())]

    def _publish(self, directory: str, bars: list[MarketBar]) -> FileManifestEntry:
        assert_storable(bars[0].provider_id)
        table = _table(bars)
        tmp_dir = self._root / TMP_DIRNAME
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f"{uuid.uuid4().hex}.parquet"
        try:
            pq.write_table(table, tmp, compression="zstd", row_group_size=131_072)
            self._validate(tmp, table)
            digest = _sha256_file(tmp)
            target_dir = self._root / directory
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"part-{digest[:16]}.parquet"
            if target.exists() and _sha256_file(target) == digest:
                tmp.unlink()  # an equivalent write already published this exact file
            else:
                os.replace(tmp, target)  # atomic on the same volume
        finally:
            tmp.unlink(missing_ok=True)

        starts = [b.bar_start_ns for b in bars]
        first = bars[0]
        return FileManifestEntry(
            data_kind="bars",
            provider_id=first.provider_id,
            feed_id=first.feed_id,
            timeframe_seconds=first.timeframe_seconds,
            partition_path=directory,
            file_path=f"{directory}/{target.name}",
            content_sha256=digest,
            row_count=table.num_rows,
            min_event_ns=min(starts),
            max_event_ns=max(starts),
            schema_version=SCHEMA_VERSION,
        )

    @staticmethod
    def _validate(path: Path, expected: pa.Table) -> None:
        metadata = pq.read_metadata(path)
        if metadata.num_rows != expected.num_rows:
            raise StoreError("written file has the wrong row count")
        written = pq.read_schema(path)
        if not written.equals(BAR_SCHEMA, check_metadata=False):
            raise StoreError("written file does not match the bar schema")
        if not pq.read_table(path).equals(expected):
            raise StoreError("written file does not read back identically")

    # -- reading -----------------------------------------------------------------------------
    def read_bars(
        self,
        *,
        provider_id: str,
        feed_id: str,
        timeframe_seconds: int,
        instrument_id: uuid.UUID,
        start_ns: int,
        end_ns: int,
        adjustment_mode: AdjustmentMode = AdjustmentMode.RAW,
    ) -> list[MarketBar]:
        """Bars with ``start_ns <= bar_start_ns < end_ns`` (half-open), one per logical bar
        (the highest revision), ordered by time. The hive partition filters let DuckDB skip every
        other provider/feed/timeframe/bucket."""

        table = self.read_bars_table(
            provider_id=provider_id,
            feed_id=feed_id,
            timeframe_seconds=timeframe_seconds,
            instrument_id=instrument_id,
            start_ns=start_ns,
            end_ns=end_ns,
            adjustment_mode=adjustment_mode,
        )
        if table is None:
            return []
        bars = [self._bar(row) for row in table.to_pylist()]
        return sorted(latest_bar_revisions(bars).values(), key=lambda b: b.bar_start_ns)

    def read_bars_table(
        self,
        *,
        provider_id: str,
        feed_id: str,
        timeframe_seconds: int,
        instrument_id: uuid.UUID,
        start_ns: int,
        end_ns: int,
        adjustment_mode: AdjustmentMode = AdjustmentMode.RAW,
    ) -> pa.Table | None:
        """The same rows as ``read_bars`` as an Arrow table (columnar, no per-row Python objects),
        for bulk consumers. The rows were validated when they were written."""

        pattern = str(self._root / "provider=*" / "**" / "*.parquet").replace("\\", "/")
        if not any(self._root.glob("provider=*/**/*.parquet")):
            return None
        params = [
            pattern,
            provider_id,
            feed_id,
            str(timeframe_seconds),
            instrument_bucket(instrument_id),
            str(instrument_id),
            adjustment_mode.value,
            start_ns,
            end_ns,
        ]
        connection = duckdb.connect(":memory:")
        try:
            return connection.execute(_SELECT_BARS, params).to_arrow_table()
        finally:
            connection.close()

    @staticmethod
    def _bar(row: dict[str, Any]) -> MarketBar:
        def dec(value: Any) -> Decimal | None:
            return None if value is None else Decimal(value)

        return MarketBar(
            instrument_id=uuid.UUID(row["instrument_id"]),
            provider_id=row["provider_id"],
            feed_id=row["feed_id"],
            quality=MarketDataQuality(row["quality"]),
            timeframe_seconds=row["timeframe_seconds"],
            bar_start_ns=row["bar_start_ns"],
            bar_end_ns=row["bar_end_ns"],
            open=Decimal(row["open"]),
            high=Decimal(row["high"]),
            low=Decimal(row["low"]),
            close=Decimal(row["close"]),
            volume=Decimal(row["volume"]),
            vwap=dec(row["vwap"]),
            trade_count=row["trade_count"],
            adjustment_mode=AdjustmentMode(row["adjustment_mode"]),
            aggregation_origin=AggregationOrigin(row["aggregation_origin"]),
            session_kind=SessionKind(row["session_kind"]),
            revision=row["revision"],
            settlement_state=BarSettlementState(row["settlement_state"]),
            received_at_ns=row["received_at_ns"],
            last_observed_at_ns=row["last_observed_at_ns"],
        )

    # -- compaction --------------------------------------------------------------------------
    def plan_compaction(self, directory: str) -> tuple[FileManifestEntry, list[str]] | None:
        """Publish the merged file for one partition WITHOUT deleting any fragment.

        Returns ``(entry, superseded_paths)``: the merged file (already verified on disk) and the
        relative paths of the fragments it replaces. The caller registers the entry, supersedes
        the old manifests and only then calls ``remove_files`` (M4.64: old files are deleted only
        after the replacement is active). ``None`` when the partition has no files."""

        folder = self._root / directory
        fragments = sorted(folder.glob("*.parquet"))
        if not fragments:
            return None
        bars: list[MarketBar] = []
        for fragment in fragments:
            table = pq.read_table(fragment)
            bars.extend(self._bar(row) for row in table.to_pylist())
        entry = self._publish(directory, list(latest_bar_revisions(bars).values()))
        survivor = self._root / entry.file_path
        if not (survivor.is_file() and _sha256_file(survivor) == entry.content_sha256):
            raise StoreError("compacted file failed verification; no fragment is touched")
        old = [f.relative_to(self._root).as_posix() for f in fragments if f != survivor]
        return entry, old

    def remove_files(self, relative_paths: Iterable[str]) -> int:
        removed = 0
        for path in relative_paths:
            target = self._root / path
            if target.is_file():
                target.unlink()
                removed += 1
        return removed

    def compact_partition(self, directory: str) -> FileManifestEntry | None:
        """File-level compaction for callers without a manifest (tests, tooling): merge, verify,
        then delete the old fragments. Idempotent: an already compact partition is unchanged."""

        planned = self.plan_compaction(directory)
        if planned is None:
            return None
        entry, old = planned
        self.remove_files(old)
        return entry

    def partitions_with_fragments(self) -> list[str]:
        """Partitions holding more than one file: the compaction candidates."""

        directories: dict[str, int] = defaultdict(int)
        for path in self._root.rglob("*.parquet"):
            relative = path.relative_to(self._root)
            if TMP_DIRNAME in relative.parts:
                continue
            directories[relative.parent.as_posix()] += 1
        return sorted(d for d, count in directories.items() if count > 1)

    # -- fsck --------------------------------------------------------------------------------
    def fsck(self, registered: Iterable[FileManifestEntry]) -> list[FsckIssue]:
        """Compare the tree with the manifest entries it is given (M4.65)."""

        issues: list[FsckIssue] = []
        entries = {e.file_path: e for e in registered}
        for path, entry in sorted(entries.items()):
            full = self._root / path
            if not full.is_file():
                issues.append(FsckIssue("MISSING", path, "registered file is not on disk"))
                continue
            if _sha256_file(full) != entry.content_sha256:
                issues.append(FsckIssue("HASH_MISMATCH", path))
                continue
            try:
                schema = pq.read_schema(full)
                rows = pq.read_metadata(full).num_rows
            except (pa.ArrowInvalid, OSError) as exc:
                issues.append(FsckIssue("CORRUPT", path, type(exc).__name__))
                continue
            if not schema.equals(BAR_SCHEMA, check_metadata=False):
                issues.append(FsckIssue("SCHEMA_MISMATCH", path))
            elif rows != entry.row_count:
                issues.append(
                    FsckIssue("CORRUPT", path, f"{rows} rows, manifest says {entry.row_count}")
                )
        on_disk = {
            p.relative_to(self._root).as_posix()
            for p in self._root.rglob("*.parquet")
            if TMP_DIRNAME not in p.relative_to(self._root).parts
        }
        for orphan in sorted(on_disk - entries.keys()):
            issues.append(FsckIssue("UNREGISTERED", orphan, "file has no manifest"))
        tmp = self._root / TMP_DIRNAME
        if tmp.is_dir():
            for leftover in sorted(tmp.glob("*")):
                issues.append(FsckIssue("TEMP_LEFTOVER", f"{TMP_DIRNAME}/{leftover.name}"))
        return issues

    def clean_temp(self) -> int:
        """Remove abandoned temp files (a crashed write); returns how many were deleted."""

        tmp = self._root / TMP_DIRNAME
        removed = 0
        if tmp.is_dir():
            for leftover in tmp.glob("*"):
                leftover.unlink()
                removed += 1
        return removed


def market_data_build_id(
    *,
    provider_id: str,
    feed_id: str,
    file_hashes: Iterable[str],
    normalization_version: str,
    adjustment_mode: AdjustmentMode,
    aggregation_version: str,
    revision_policy: str,
) -> str:
    """Deterministic id of a series build (M4.61): a changed source file or version changes it."""

    payload = "\n".join(
        [
            provider_id,
            feed_id,
            *sorted(set(file_hashes)),
            normalization_version,
            adjustment_mode.value,
            aggregation_version,
            revision_policy,
        ]
    )
    return f"mdb_{hashlib.sha256(payload.encode()).hexdigest()[:32]}"
