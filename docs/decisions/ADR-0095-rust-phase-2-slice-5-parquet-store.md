# ADR-0095 --- Rust migration, phase 2, slice 5: the Parquet bar store

Status: Proposed. The owner chose this slice on 2026-11-20 (after ADR-0094).

Date: 2026-11-20

## Context

`marketdata/parquet_store.py` writes canonical bars as Parquet files under a hive-partitioned tree
(`provider=/feed=/timeframe=/year=/month=/bucket=`), one file per partition, atomically and idempotently, under
content-addressed names, and reads them back through DuckDB. A Rust backfill handler must write files the Python
reader (and DuckDB) accept, and read files the Python writer made, because during the migration both implementations
share one tree.

## Source requirements

`spec/milestones/M04.md` M4.51-M4.58, M4.63-M4.65, M4.90 (layout, atomic and idempotent writes, decimal128(38,18),
never round, revisions); ADR-0006 (Parquet and DuckDB for large local history); ADR-0094.

## Decision

1. A crate `agici-store` (arrow-rs and parquet, zstd): `instrument_bucket`, `partition_dir`, `write_bars`, `read_bars`.
   The file schema is exactly `BAR_SCHEMA` (21 columns, `decimal128(38,18)` for prices and volume, non-null except
   `vwap` and `trade_count`), zstd-compressed, row groups of 131,072.
2. **Compatibility, not byte identity.** Two Parquet writers embed different metadata, so the same bars written by
   Python and by Rust have different bytes and therefore different content-addressed names. That is accepted: a double
   write leaves two fragments in a partition, and reads already keep one row per logical bar (highest revision, ties
   to the later observation). Compaction merges them. The write path is otherwise the same: temp file under `.tmp`,
   read back and checked (row count, schema, identical rows), hashed, then renamed to `part-<sha16>.parquet`; an
   existing file with the same hash is left alone.
3. **Never rounded.** A value that cannot be held exactly in `decimal128(38,18)` is rejected with an error, as in
   Python.
4. **Verified in both directions:** Python writes and Rust reads; Rust writes and Python reads (its own
   `HistoricalBarStore.read_bars`, DuckDB, and `pq.read_schema` equality with `BAR_SCHEMA`); the bucket, partition
   directory and manifest entry are compared for generated bars.
5. Not in this slice: compaction, `fsck`, the manifest registration in PostgreSQL (2.6).

## Alternatives considered

* **Shell out to Python for storage.** Rejected: the Rust handler must not need an interpreter.
* **DuckDB from Rust for reads.** Rejected: a C++ build of DuckDB for a directory walk and a column read.

## Consequences

arrow and parquet are a large dependency tree (and zstd's C library); build time grows. Duplicate fragments can exist
until compaction.

## Security/risk impact

Local files under the data root only; no network. Paths are built from provider and feed names, so a name containing
a path separator is refused rather than used.

## Migration/rollback

Nothing calls the crate except tests. Rollback is deleting it; files it wrote remain valid Parquet for Python.

## Revisit trigger

Slice 2.6: the PostgreSQL coverage, gap and manifest writes.

## Slice 2.5 results (2026-11-20)

Built: `crates/agici-store` (arrow-rs and parquet 60.1, zstd; about 600 lines, 3 unit tests) and three
`agici_native` functions (JSON in and out). The cross-read tests pass (7): the bucket and partition directory agree
with Python for 500 random bars; Python writes 9,000 bars and Rust reads identical bars (several Arrow batches per
file); Rust writes and Python's `HistoricalBarStore.read_bars`, DuckDB, `pq.read_schema` equality with `BAR_SCHEMA`
and Python's own `fsck` against Rust's manifest entries all accept the files; manifest entries match Python's in
partition, row count and event range (file names differ, as decided); a repeated write adds no file and leaves no
temp file; revisions resolve across fragments written by both languages; a value that would round is refused by both
and nothing is published; a provider name containing a path separator is refused. Inverting the revision rule was
caught. 58 Rust tests in the workspace.

Not covered: compaction and `fsck` in Rust, the zstd level (Python's pyarrow default and Rust's differ slightly, which
only changes file size), and very large partitions. Manifest registration is slice 2.6.

## CI wiring (2026-11-21)

`.github/workflows/rust.yml` gained a `database` job (ubuntu, PostgreSQL 18 service, migrations applied,
`AGICI_REQUIRE_DB=1`). It runs the whole Rust suite against the real database, builds the worker binary and the
extension, then runs the differential tests and the black-box worker tests and fails if any of them is skipped. The
path filters now include the jobs, marketdata and alembic sources. Not yet run on GitHub: the same commands were run
locally, and the YAML parses and passes the contract tests.

## Verification sources

`apps/api/src/trading_platform/marketdata/parquet_store.py`, `dedup.py`;
`apps/api/tests/unit/marketdata/` and `tests/integration/` (store tests).
