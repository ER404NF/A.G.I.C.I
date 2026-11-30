# ADR-0091 --- Rust migration, phase 2, slice 1: the job worker

Status: Proposed. The owner decided on 2026-11-20 to continue to phase 2 of ADR-0090. This ADR authorizes slice 2.1
only; every later slice needs its own decision.

Date: 2026-11-20

## Context

ADR-0090's pilot measured that swapping one Python function for a Rust one buys little (the cost is the Python-object
work at the boundary on every call). Phase 2 therefore moves whole services, not leaf functions. Its three candidates
are the job worker, the provider adapters and the live market-data runtime.

The worker is the right first slice, but not for its handlers. Its real job types are `market_data.backfill` and
`market_data.gap_repair`, and both sit on the whole market-data stack: the Parquet store, the provider adapters, the
coverage tables. Those cannot move first. What every later slice needs is the **service chassis** (settings, the
PostgreSQL connection, signal handling, logging) and the **queue mechanics** (claim, lease, renew, recover, finish),
which are small, precisely specified (M1.15, M1.40, M1.44) and covered by existing integration tests. The only job
type both implementations can run today is `system.self_test`.

## Source requirements

`spec/milestones/M01.md` M1.15 (queue, claim algorithm, lease handling, worker entrypoint), M1.40 (graceful
shutdown), M1.44 (the required queue test cases), M1.6.2 (fail-fast secret handling); ADR-0002 (PostgreSQL is the
primary store); ADR-0090 (the staged migration, and the rules for Rust code); `AGENTS.md` (ambiguous outcomes are
reconciled, never blindly retried; no LIVE).

## Decision

1. **Slice 2.1 is a Rust job worker, dark by default.** A separate binary, `agici-worker`, that no script starts. It
   implements only `system.self_test`. Nothing in the application changes unless an operator starts it.
2. **Three crates:** `agici-config` (settings), `agici-jobs` (the store trait, the PostgreSQL store, the worker loop,
   handlers) and `agici-worker` (the binary). `agici-config` reads what `core/config.py` reads, in the same order:
   the process environment, then the repository-root `.env`; the same names and defaults; `POSTGRES_PASSWORD_FILE`
   relative to the repository root; a missing or empty secret is a startup error. `PGOPTIONS` is honored, as the
   Python tests use it to point a process at a throwaway schema.
3. **Same table, same semantics, no schema change.** Claim with `FOR UPDATE SKIP LOCKED` in the order `priority`,
   then `created_at`; a lease that is renewed every third of its length; every state change guarded on
   `lease_owner` so a worker that lost its lease cannot overwrite the outcome; an expired lease requeues a
   retry-safe job with attempts left and otherwise **fails closed** (`LEASE_EXPIRED`, `LEASE_EXPIRED_UNSAFE`); the
   same error-message shape and backoff (1 s, doubling, capped at 60 s). Alembic stays the migration authority.
4. **A worker claims and recovers only the job types it implements.** Otherwise a Rust worker would claim a
   Python-only `market_data.backfill` job and fail it closed as unknown. A type implemented by both (today
   `system.self_test`) may be claimed by either; `SKIP LOCKED` guarantees one. The day a type is implemented only in
   Rust, the Python worker must exclude it: that exclusion is a constant in `jobs/handlers/__init__.py`, changed in
   the same commit as the promotion, never an environment flag.
5. **One deliberate difference from Python:** the Rust worker survives a transient database error (it logs, waits
   one poll interval and tries again) where the Python worker's loop exits. A lease that cannot be renewed because
   the database is away lapses and is recovered as usual.
6. **Verification:** Rust integration tests against a throwaway schema cloned from the real `jobs` table
   (`CREATE TABLE ... (LIKE public.jobs INCLUDING ALL)`), mirroring the Python queue tests case for case; the existing
   real-process test (a console event, a clean exit) run against the binary; and a mixed fleet, a Python worker and
   the Rust binary on one queue, in which every job runs exactly once and a Python-only type is never touched.

## Alternatives considered

* **Port the backfill handler first.** Rejected: it drags in the Parquet store, two provider adapters and the
  coverage tables in one step, with no way to verify the pieces separately.
* **Expose the claim and renew functions to Python through PyO3.** Rejected for the reason in ADR-0090: a boundary
  crossing per call. The worker is a loop; it belongs in one language.
* **Wait and start with the live runtime.** It is where Rust helps most, but it is coupled to the API process
  (the in-process bus, the live indicator hub). It needs this chassis first.

## Consequences

* Two worker implementations exist side by side until the Python one is retired. The mixed-fleet test is what makes
  that safe, and the type allow-list is what keeps it from corrupting the queue.
* The chassis built here (settings, pool, signals, logging) is what the next slices reuse.
* sqlx is added with runtime-checked queries; there is no compile-time query checking, so no build-time database.

## Security/risk impact

The worker reads the same password file as the API and never prints it (its `Debug` output is redacted). It runs no
AI component and exposes no credentials to one. No broker code exists and none is added; nothing can enable LIVE.
The dependency set grows by sqlx, tokio, chrono, uuid, serde_json and tracing; `Cargo.lock` stays committed.

## Migration/rollback

Slice 2.1 changes no data, schema or default behavior. Rollback is not starting the binary, or deleting the three
crates. Promotion of any job type to Rust ownership is a later, separate decision.

## Revisit trigger

After slice 2.1: the Rust tests and the mixed-fleet test pass, and the owner chooses the next slice. The natural
candidates are a provider adapter (the Coinbase REST candles, checked against the Python mapper on recorded
payloads) and then the backfill handler that composes it with this worker.

## Verification sources

`apps/api/src/trading_platform/jobs/` (`repository.py`, `worker.py`, `handlers/`);
`apps/api/src/trading_platform/db/models/job.py`; `apps/api/src/trading_platform/core/config.py`;
`apps/api/tests/integration/test_jobs_postgres.py`; `apps/api/tests/integration/test_worker_process_postgres.py`.

## Slice 2.1 results (2026-11-20)

**Built:** `agici-config` (about 435 lines including tests), `agici-jobs` (about 2,070), `agici-worker` (about 80); a
2.6 MB release binary; `Cargo.lock` now locks 191 packages. Versions: sqlx 0.9.1, tokio 1.54.1, chrono 0.4.45,
uuid 1.26.1, serde_json 1.0.154, tracing 0.1.44, tracing-subscriber 0.3.23, thiserror 2.0.21. sqlx 0.9 needs Rust
1.94, so the workspace minimum is 1.94. sqlx also refuses a dynamically built SQL string unless it is marked
audited; the library uses only literal queries, and the test harness marks its generated-schema DDL.

**Verification.** 29 Rust tests for the slice pass against the real PostgreSQL: settings 8; worker unit 2; queue 7
(24 concurrent claimers over 8 jobs claim each once; priority then FIFO; future jobs hidden; lease hidden then
requeued once; a stale owner cannot complete, renew or fail; fail-closed codes; the type allow-list); worker 12
(the round trip; Python's exact error text; 1 s then 2 s backoff, then failure; a non-retry-safe error is terminal;
lease renewal, including one that survives a failed renewal; interruption releasing or failing closed;
completion within the grace; draining and stopping; recovery; a loop that survives a failing store). Four Python
black-box tests run the real binary: a clean exit with status 0 on the console event; a mixed fleet of 24 jobs, each
run exactly once with both workers taking part; a Python-only type left untouched and later claimed by Python; and a
Rust worker killed mid-job, recovered by the Python worker's scan and finished. The original Python worker tests
still pass.

**The harness can fail.** Dropping `SKIP LOCKED` was caught by the 24-way concurrent test and NOT by the simpler
two-worker race; weakening the lease-owner guard was caught by the stale-owner test. `AGICI_REQUIRE_DB=1` makes a
missing database fail the Rust tests instead of skipping them, and a negative check confirms it.

**Throughput (a whole service, this machine):** draining 300 `system.self_test` jobs, the Python worker managed 84
jobs/s cold and 134 warm; the Rust process 446 and 469, including its own startup. About 3.5 to 5 times. Part of that
is the claim being one statement instead of a select, an update and a commit, so it is not all the language; and the
jobs do no work, which exaggerates per-job overhead. It is the opposite of the pilot's leaf-function result, which
supports moving whole services.

**Found on the way:** a worker whose standard output is an unread pipe blocks on its next log line once the pipe
fills (a few kilobytes on Windows). The test harness now logs to a file. Operators must not leave the output of a
long-running worker attached to an unread pipe.

**Not done:** CI does not run the database-backed Rust tests or the black-box tests yet. `rust.yml` has no database;
the integration workflow needs a step that builds the binary and runs both, with `AGICI_REQUIRE_DB=1`.
