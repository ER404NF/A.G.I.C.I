# ADR-0094 --- Rust migration, phase 2, slice 4: backfill planning

Status: Proposed. The owner asked on 2026-11-20 for the Rust backfill handler. That handler is several slices; this
ADR authorizes the first, its pure planning half, and records the plan for the rest.

Date: 2026-11-20

## Context

`market_data.backfill` (`marketdata/backfill_job.py`, `backfill.py`) is not one piece of code. It plans what is
missing against stored coverage and open gaps, clamps the range to what the provider can serve, fetches window by
window under a shared rate budget and a disk guard, writes raw artifacts, writes bars to the content-addressed
Parquet store, and records coverage and gaps in PostgreSQL. A Rust handler that owns the job type must reproduce all
of it, because ownership is all or nothing (ADR-0091, rule 4): a half-port cannot claim the type.

## Source requirements

`spec/milestones/M04.md` M4.83 (the backfill job), M4.18-M4.23, M4.86; ADR-0090 (partial port, steps aside);
ADR-0091 (job-type ownership); ADR-0092 and ADR-0093 (the Coinbase core and client).

## Decision

1. **The handler is built in slices; the job type is promoted only when all are done and verified:**
   2.4 planning (this ADR); 2.5 the Parquet store (format-compatible with the Python files and manifests);
   2.6 the PostgreSQL coverage, gap and raw-artifact writes plus the shared rate budget and disk guard; 2.7 the
   assembled handler, and only then the promotion (Python excludes the type, in the same commit).
2. **Slice 2.4:** a pure crate `agici-backfill`: `merge_intervals`, `subtract_intervals`, `missing_intervals`,
   `coalesce_requests`, `clamp_to_provider`, and the request payload with its canonical JSON and idempotency key
   (`"backfill:" + sha256(canonical)[:40]`, where canonical is `json.dumps(sort_keys, compact, ASCII-escaped)`).
3. **Partial by design:** a payload outside the plain grammar (an integer as a float or an overflowing number, a
   UUID in any form but the canonical hyphenated one, a non-string provider or enum, a date not written
   `YYYY-MM-DD`) returns "not mine" and Python decides.
4. The differential test compares each function with its Python twin on generated inputs, including intervals that
   touch, overlap, nest and are empty, requests of several series, and ASCII-escaping edge cases in the key.

## Alternatives considered

* **Port the handler in one step.** Rejected: it cannot be verified piece by piece, and the Parquet format
  compatibility alone is a slice of its own.
* **Skip the Python twin and test with examples.** Rejected: the idempotency key must match byte for byte or the same
  request becomes two jobs.

## Consequences

The idempotency key becomes a contract between two languages for as long as both enqueue or claim these jobs.

## Security/risk impact

No network, no credentials, no file or database access in this slice.

## Migration/rollback

Nothing calls the crate except tests; rollback is deleting it.

## Revisit trigger

Slice 2.5, the Parquet store.

## Slice 2.4 results (2026-11-20)

Built: `crates/agici-backfill` (about 400 lines, 5 unit tests; sha2 is the one new dependency) and six
`agici_native` functions. The differential test passes: 20,000 random interval sets for merge, subtract and missing
(touching, overlapping, nested, empty and inverted intervals); the idempotency key and canonical JSON byte for byte
on 5,000 payloads, including quotes, backslashes, control characters, accents and an emoji (a surrogate pair);
payloads outside the grammar either stepping aside or agreeing; coalescing over 2,000 batches of several series;
clamping over every real `SourceLimits` and 300 synthetic ones. Turning "touching intervals merge" into "overlapping
intervals merge" was caught by two tests. 55 Rust tests in the workspace.

Remaining for the handler (ADR-0094, decision 1): 2.5 the Parquet store, 2.6 the PostgreSQL coverage, gap and
raw-artifact writes with the shared rate budget and disk guard, 2.7 assembly and promotion. None of the three is
small; the Parquet store must produce files and manifests the Python reader accepts, and the Python writer's files
must be readable by Rust, which needs a cross-read test in both directions.

## Verification sources

`apps/api/src/trading_platform/marketdata/backfill.py`, `backfill_job.py`, `providers/limits.py`;
`apps/api/tests/unit/marketdata/` (backfill tests).
