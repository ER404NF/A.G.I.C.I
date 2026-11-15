# ADR-0006 --- Parquet + DuckDB for large local history

Status: Accepted

Date: 2026-09-13

## Context

Large historical time-series data (minute bars, tick-level history) needs
a storage/query strategy. TimescaleDB (a PostgreSQL time-series
extension) is a common choice, but this is a one-node, zero-budget
prototype.

## Source requirements

`spec/milestones/M01.md` M1.1.3, M1.49 (ADR-0006).

## Decision

Do **not** make TimescaleDB a foundational dependency. Use:
- PostgreSQL for transactional application state (accounts, sessions, jobs);
- Parquet for large immutable historical datasets (already established
  in M0.31/M0.32's data lake layout — `data/parquet/`);
- DuckDB for local analytical scans/backtest preparation directly against
  Parquet files, with filter/projection pushdown
  (https://duckdb.org/docs/stable/data/parquet/overview).

## Alternatives considered

TimescaleDB from the start — rejected. It would prematurely couple the
project to a specific time-series database extension before there's a
measured workload that needs it.

## Consequences

A later market-data milestone (M4+) may add PostgreSQL partitioning,
indexes, or a dedicated time-series layer if measured workloads actually
justify it — this decision is deferred, not permanently rejected.

## Security/risk impact

None — DuckDB operates read-only against local Parquet files with no
network exposure or new credential surface.

## Migration/rollback

Add a dedicated time-series layer later without disrupting the
PostgreSQL transactional store, since historical data was never stored
there in the first place.

## Revisit trigger

Once a measured time-series workload (e.g. heavy windowed aggregation
or high-frequency range queries) actually needs a dedicated
time-series database — not before, per M1.1.3's "deferred, not
rejected" framing.

## Verification sources

`spec/milestones/M01.md` M1.1.3; DuckDB Parquet docs.
