# ADR-0097 --- Rust migration, phase 2, slice 7: the backfill handler's runtime, assembly and promotion

Status: Accepted and implemented. The owner asked on 2026-11-21 to start slice 2.7 (ADR-0094, decision 1); stabilization completed on 2026-11-30 and GitHub CI verification completed on 2026-12-02.

Date: 2026-11-21

## Context

Slices 2.4 to 2.6 ported the planning, the Parquet store and the PostgreSQL metadata writes. What `run_backfill`
and `backfill_job.handle` still do that Rust does not: take a slot from the **shared rate budget** (PostgreSQL, one
window across every process), consult the **disk guard**, **retry** a provider call with backoff, keep a **raw
artifact** (gzip file plus manifest row), **ingest** the bars (an ingest run, the files, coverage, gap closing in one
transaction), close answered gaps, and report the result. Only then can a handler claim the job type.

There is also a finding that decides how promotion can work. The Rust provider code covers **Coinbase only**. A
`market_data.backfill` job for Alpaca (and its session classifier from the stored calendar) exists only in Python.
ADR-0091 rule 4 makes job-type ownership all or nothing, so promoting the type to Rust today would strand every Alpaca
backfill job as `UNKNOWN_JOB_TYPE`.

## Decision

1. **Slice 2.7 is three steps, each verified before the next:**
   * **2.7a, the runtime pieces** (this ADR's first step): a crate `agici-runtime` with the shared rate budget
     (`SharedRateBudget`, same tables, same advisory-lock key, same reserves), the disk guard, the provider retry
     policy, and the raw artifact store; each held to its Python twin.
   * **2.7b, assembly:** the ingest step and `run_backfill` for the Coinbase provider, registered as a Rust handler
     for `market_data.backfill`, **not claimed by default** (an explicit opt-in constant, off).
   * **2.7c, promotion:** only after the owner decides how Alpaca jobs are handled (see below).
2. **Promotion options, to be decided at 2.7c:** (A) a payload-aware claim: the Rust worker claims
   `market_data.backfill` only where `payload->>'provider_id' = 'coinbase_exchange'` and the Python worker excludes
   exactly those, in one commit; (B) keep the Rust handler dark until an Alpaca adapter is ported (a later slice);
   (C) never promote this type, and use the Rust handler only from tests. This ADR recommends (A) if the owner wants
   Rust to run backfills sooner, otherwise (B).
3. **Partial by design:** the budget, disk guard, retry and raw store take plain inputs and return `None` or an
   error instead of guessing for anything outside the grammar they were verified on.

## Alternatives considered

* **Promote the whole type now.** Rejected: it breaks Alpaca jobs (above).
* **One big slice.** Rejected: five independent behaviors, each needs its own differential test.

## Consequences

Two implementations draw from one shared rate window. That is intended (the table and lock key are shared) and is
exactly what the differential test for the budget protects.

## Security/risk impact

No credentials: Coinbase public candles need none. The raw store writes only under the data root and refuses names
outside `[a-z0-9_]{1,40}`. SQL is parameterized.

## Migration/rollback

Nothing is claimed by Rust until 2.7c. Rollback is deleting the crate.

## Revisit trigger

The end of 2.7a, to start 2.7b.

## Slice 2.7a results (2026-11-21)

Built: `crates/agici-runtime` (the shared rate budget, the disk guard, the retry policy, the raw artifact store; about
700 lines, 3 unit tests; flate2 is the one new dependency) and eight `agici_native` functions for the tests. The
differential tests (12) show: the directory size and pause reason equal Python's on a generated tree; the disk wording
and level equal Python's on 2,000 generated usages around the 85% and 100% thresholds; the retry delay equals
Python's sleeps on 3,000 generated failures (exponential, cap, a `Retry-After` that lengthens the wait only for rate
limits); the per-minute share equals Python's for every limit from 1 to 2,499 and for every recorded provider; the
advisory-lock key is identical (so a Rust and a Python process really contend for one lock); raw files are readable
across languages in both directions and a repeat adds no file; and the shared budget makes the same grant and
refusal decisions as Python over three scripted sequences, grants the same number of slots per priority and capacity
(the reserves), and ends with the same rows. One test runs both languages against **one** schema: a grant by Python is
used up for Rust, and a 429 noted by Rust blocks Python. Three injected bugs (a changed P3 reserve, a warning
threshold of 80%, and a `Retry-After` that ignores the cap) were each caught; the first was NOT caught by the scripted
sequences alone and needed the per-priority slot count, which is now a test. 62 Rust tests in the workspace.

Not covered: that the raw files are byte-identical across languages (they are not: zlib and the Rust deflate differ;
both read each other's, and the name is the content hash); a long-running `acquire` that sleeps (the loop is the same
three lines as Python's, the decision it repeats is what is tested).

Next: 2.7b, the ingest step and `run_backfill` for Coinbase, behind an off-by-default switch; then the decision on
promotion (this ADR, decision 2).

## Slice 2.7b results (2026-11-21)

Built: `crates/agici-backfill-job` (about 700 lines): the ingest step (an ingest run, the Parquet files, then one
transaction for the manifest, the coverage and the gap closing), the planner against stored coverage and open gaps,
the per-window loop with the disk guard, the shared budget drawn for every attempt (a 429 blocks every process), retry,
raw artifacts, empty answers recorded as coverage, answered gaps closed UNRESOLVABLE, and the result in Python's shape;
plus `backfill_handler` (a `HandlerSpec`, retry-safe). One `agici_native` function (`backfill_job_run`) runs it for the
tests; it releases the GIL, because a test server in the same process needs it to answer (found when every request
timed out).

The differential test runs the real Python adapter and `run_backfill` against one scripted local Coinbase and the
Rust job against another copy of it, each with its own schema and its own Parquet and raw trees, the clock fixed.
Seven scenarios agree exactly on the reported result, the error, every row of six tables (files, coverage, gaps, raw
artifacts, ingest runs, rate-budget draws; file names and hashes aside), the bars read back from each tree
(including PROVISIONAL versus SETTLED_BY_POLICY and the received time), and the number of requests the server saw:
a plain run with covered time, a gap that resolves and one closed UNRESOLVABLE; the newest bars provisional; a window
with no bars (still coverage); a 429 with `Retry-After` waited out and retried; a 500 that never clears (four
attempts, then the same error); a 404 (no retry); and a second run that fetches nothing. A job for another provider
and one for an unknown instrument fail with Python's words (the first test run found the provider name wrongly fixed
in the message; fixed). Three injected bugs (the coverage end taken as the minimum, a bar never provisional, no
budget draw) were caught.

Not covered: the disk guard pausing a run (it needs a full gigabyte; the guard itself is tested in 2.7a); a raw
copy that fails to store (the note names a Rust error class, Python names its own); a payload outside the grammar of
`Request::from_payload` (it fails with a ValueError where Python might run it: this is why the claim rule in 2.7c must
be payload-aware); any provider but Coinbase. **Nothing is wired into the worker binary**: `backfill_handler` exists
and is tested through the test hook, and no process registers it.

Next: 2.7c, the promotion, which needs the owner's decision (this ADR, decision 2).

## Slice 2.7c results (2026-11-21): promotion, Coinbase-only claim (owner's decision)

Done: jobs of type `market_data.backfill` whose `payload->>'provider_id'` is `coinbase_exchange` are owned by the Rust
worker; every other backfill (another provider, no provider, a non-string provider) stays with Python, so each job has
exactly one owner. Rust: `PAYLOAD_RULES` (`agici-jobs/src/model.rs`) applied to claim and recovery; the worker binary
registers `backfill_handler` (`DATA_ROOT`, `MARKET_DATA_MAX_LOCAL_GB`, `AGICI_COINBASE_BASE_URL` as a test hook).
Python: `RUST_OWNED_JOBS` (`jobs/repository.py`) excluded from claim and recovery, in this same change; a test parses
both lists and holds them equal. Tests: 3 Rust queue cases, 3 Python queue cases, and a real Rust worker process that
runs a Coinbase backfill against a local server (files, coverage, raw artifacts, result) while an Alpaca backfill
stays queued. Injected bugs (Python exclusion removed; Rust rule changed) were each caught.

**Operational consequence:** a Coinbase backfill now runs ONLY if `agici-worker` is running. The Python worker will
leave it queued. Nothing starts `agici-worker` yet. Not done: a run script/CI step for the new tests and release
binary in the database job, a final full-suite run after the last edits, and a payload outside the Rust grammar
fails with ValueError instead of falling back to Python.

## Slice 2.7c stabilization results (2026-11-30)

The provider-only ownership predicate above was too broad: a malformed or manually created Coinbase payload could
be claimed by Rust even though `agici_backfill::Request::from_payload` would reject it and Python might have accepted
it. Ownership is now restricted to the canonical typed and bounded M4.83 payload grammar (UUID, string provider and
feed, `BAR`, supported adjustment/session values, integer nanosecond bounds and timeframe, and `start_ns < end_ns`).
Anything outside that grammar is left to Python. The same predicate applies to normal claim and expired-lease
recovery in both implementations; numeric casts are guarded so malformed JSON cannot make the queue query fail.

Regression tests cover canonical ownership plus non-string fields, whitespace numerics, braced UUIDs, missing fields,
other providers, claim, and recovery. The real Rust worker process/differential set passed (69 tests). The release
worker and PyO3 extension were rebuilt. `cargo fmt --check`, workspace clippy with warnings denied, and the complete
Rust workspace passed (65 passed, 1 ignored opt-in live Coinbase test). The complete backend suite passed (6,759
passed, 10 skipped), as did Ruff, mypy over 432 source files, all 1,843 Vitest tests, frontend lint/typecheck/build,
bundle secret scan, and OpenAPI drift. The lease-renewal tests were also made scheduler-safe by waiting for an
observed lease extension instead of sleeping for a fixed interval; repeated runs passed.

The operational gap above is also closed: `scripts/dev.ps1` and `scripts/dev.sh` start the Rust worker (and build it
on first use when available). GitHub CI verification completed on 2026-12-02 in PR #27 at head `cb8f9617`: Backend,
Frontend, Integration, Rust unit tests on Ubuntu and Windows, Rust-vs-Python differential tests on Ubuntu and
Windows, and Rust with PostgreSQL all passed. Integration also verified the explicit API/worker shutdown before
`setup-uv` cache cleanup. A fully seeded browser E2E rerun was attempted against a newly created throwaway
`trading_platform_e2e` database and scratch data root, but the host exhausted its Windows paging file while loading
Python's socket module before the bounded public Coinbase import. That optional run is not counted as a pass; the
development database was not touched and LIVE was not enabled.
