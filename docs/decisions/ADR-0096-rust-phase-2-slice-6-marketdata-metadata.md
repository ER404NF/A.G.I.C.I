# ADR-0096 --- Rust migration, phase 2, slice 6: market-data metadata in PostgreSQL

Status: Proposed. The owner chose this slice on 2026-11-21 (after ADR-0095 and the CI wiring).

Date: 2026-11-21

## Context

The backfill handler records what it did in PostgreSQL: the manifest of published Parquet files, the coverage
intervals, the state of known gaps, the raw provider artifacts and the ingest run. In Python this is
`marketdata/repository.py` and `ingest.py`. A Rust handler must write the same rows in the same way, because both
implementations share the tables during the migration (ADR-0090) and the planner reads coverage and gaps back.

## Source requirements

`spec/milestones/M04.md` M4.50-M4.52, M4.59-M4.62, M4.90 (manifest publication precedes the coverage update);
ADR-0090, ADR-0091, ADR-0094 (decision 1), ADR-0095.

## Decision

1. A crate `agici-marketdb`: plain async functions over a `PgConnection`, so the caller owns the transaction (the
   Python functions take a session and leave commit to the caller, for the same reason: M4.90 wants files, coverage
   and gap changes in ONE transaction). Runtime-checked queries; Alembic stays the schema authority.
2. **Ported, with the Python semantics:** `register_files` (idempotent by path, a different hash for a known path is a
   conflict and never overwrites, an identical superseded file becomes active again), `market_data_build_id`,
   `extend_coverage` (merges every interval it touches, intervals that only touch merge), `coverage_intervals`,
   `open_gaps`, `set_gap_status` (a resolved gap is not reopened; `resolved_at` for RESOLVED and UNRESOLVABLE),
   `register_raw_artifact` (idempotent by path), `start_ingest_run` and `finish_ingest_run` (error text cut to 500).
3. **Not ported here:** `record_gaps` and gap detection. The backfill handler never passes expected bucket starts, so
   it never records gaps; the gap scanner and repair jobs stay in Python. Compaction (`supersede_files`) stays too.
4. **Verified against Python on the same database:** a differential test runs one scripted sequence of operations
   through the Python repository against one throwaway schema and through the Rust crate (via the extension) against
   another, then compares the resulting rows column by column (ids and server timestamps excluded) and the return
   values of each call. Errors must agree in kind.
5. The extension gains one function that runs such a script, using the repository's own settings. It exists for the
   test; nothing in the application calls it.

## Alternatives considered

* **Port the whole repository.** Rejected: most of it (latest quotes, sessions, corporate actions) is not used by
  backfill and would be unreviewed code with no caller.
* **Compare with hand-written expected rows.** Rejected: the Python repository is the oracle and drifts are exactly
  what the test is for.

## Consequences

Two writers now maintain the same tables. Coverage extension is read-modify-write in both, so two concurrent
extensions of overlapping windows can race in either language; the backfill job type has one owner at a time
(ADR-0091), which keeps that unchanged.

## Security/risk impact

SQL is parameterized; no statement text is built from input. No credentials leave the process.

## Migration/rollback

Nothing calls the crate except tests. Rollback is deleting it.

## Revisit trigger

Slice 2.7: the assembled handler (rate budget, disk guard, ingest transaction) and the promotion.

## Slice 2.6 results (2026-11-21)

Built: `crates/agici-marketdb` (about 450 lines, 1 unit test; sha2 is the only new dependency of its own) and two
`agici_native` functions (`marketdb_run`, `marketdb_build_id`) for the tests. The differential test runs four seeded
scripts of 220 operations each (register files including path conflicts and re-registration, coverage extension over
touching, overlapping and empty ranges, coverage and gap reads, status changes including reopening a resolved gap and
an unknown gap, repeated raw artifacts, ingest runs with error text around the 500-character cut) through the Python
repository in one schema and through Rust in another, one transaction per operation. Every answer, every error kind
and every resulting row (five tables) is identical; the build id matches Python on 200 random inputs. Two injected
bugs (coverage that no longer merges intervals which touch at their start, and a 499-character error cut) were each
caught. 59 Rust tests in the workspace; mypy, ruff and clippy clean.

Not covered: `record_gaps`, gap detection and `supersede_files` (stay in Python, see decision 3); concurrent
extension of overlapping coverage (a race in both languages, unchanged); the rate budget and disk guard, which move
to slice 2.7 with the assembled handler.
