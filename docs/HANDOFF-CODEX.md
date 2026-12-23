# Handoff: A.G.I.C.I (read this first)

Written 2026-11-30 for the next coding agent (Codex). Everything below was done with Claude Code in one long session.
**Nothing is committed.** The owner said "leave uncommitted"; do not commit or push unless asked.

Follow `AGENTS.md` (PAPER-first; no LIVE; no broker credentials near AI; do not weaken tests; small changes with tests; stop and report a blocker with its source section). Read `spec/CODING_ORDER.md` before spec-driven work.

## 1. What this project is, and the machine

* A PAPER-first trading/research platform. Python API (`apps/api`, FastAPI, SQLAlchemy, Alembic), React web (`apps/web`, pnpm), PostgreSQL 18.
* Windows 11, Native PostgreSQL 18 (not Docker). Secrets in `secrets/` and `.env` (never print or commit them).
* Tools: `uv` for Python (`apps/api/.venv`), `pnpm`, Rust (pinned in `rust-toolchain.toml`, 1.100.0), `maturin` 1.16 via `uvx`.
* Shells: Git Bash and PowerShell both work. In Git Bash put `$HOME/.cargo/bin` and `$HOME/.local/bin` on `PATH`. Complex heredocs with quotes broke in the bash tool once: write files with the editor instead.

## 2. Work done in this session

### A. Environment rebuilt on D:
Venv, node_modules, pnpm, secrets/.env, PostgreSQL 18, migrations, owner, `doctor` PASS.

### B. Ten bug fixes (each has a regression test)
Files: `.github/workflows/integration.yml`; `apps/api/src/trading_platform/{cli.py, core/rate_limit.py, data_sources/providers/sec/mapper.py, indicators/service.py, jobs/worker.py, marketdata/manual_import.py, news/domain/timestamps.py}`; `apps/web/src/pages/instrument/instrument-page.tsx` (+test). Tests are under `apps/api/tests/{unit,integration,contract}`.

### C. Staged Rust migration (the main thing), ADR-0090 to ADR-0097
Strangler approach. Fixed seams: the OpenAPI contract, the same PostgreSQL schema (Alembic stays authoritative), Python tests as the oracle. Rule: Rust answers only a grammar it was verified on and otherwise steps aside (returns `None`/error), and a **differential test** compares Rust to Python on generated inputs, with an injected-bug check proving the test can fail.

| ADR | Slice | Crate(s) |
|---|---|---|
| 0090 | plan + pilot: news timestamp normalizer | `agici-timestamps`, `agici-py` |
| 0091 | 2.1 job worker (claim/lease/renew/recover) | `agici-config`, `agici-jobs`, `agici-worker` |
| 0092 | 2.2 Coinbase candles core | `agici-coinbase` |
| 0093 | 2.3 Coinbase HTTP transport | `agici-coinbase-http` |
| 0094 | 2.4 backfill planning (pure) | `agici-backfill` |
| 0095 | 2.5 Parquet bar store | `agici-store` |
| 0096 | 2.6 market-data metadata in PostgreSQL | `agici-marketdb` |
| 0097 | 2.7a runtime (shared rate budget, disk guard, retry, raw artifacts) | `agici-runtime` |
| 0097 | 2.7b the Coinbase backfill job | `agici-backfill-job` |
| 0097 | 2.7c promotion (Coinbase-only claim) | `agici-jobs`, `agici-worker`, Python `jobs/repository.py` |

Each ADR has a "results" section with exactly what was verified and what was NOT. Read ADR-0097 last; it is the current state.

`crates/agici-py` builds the PyO3 extension `agici_native` (abi3, editable-installed in `apps/api/.venv`). It holds test hooks (`marketdb_run`, `runtime_*`, `backfill_job_run`, `store_*`, ...). The application does not call them, except `normalize_timestamp` when `AGICI_TIMESTAMPS_IMPL=rust` is set.

### D. Promotion (slice 2.7c), the thing to understand
`market_data.backfill` jobs are **owned by the Rust worker** only when they name `coinbase_exchange` and carry the
canonical typed and bounded M4.83 payload accepted by the Rust parser. Malformed/manual payloads and all other
backfills (Alpaca, no provider, non-string provider) stay with Python. The Rust and Python ownership predicates must
change together:
* Rust: `PAYLOAD_RULES` plus `RUST_CLAIM_FILTER_SQL` in `crates/agici-jobs/src/model.rs` (applied to claim and recovery in `pg.rs`).
* Python: `_rust_owned()` in `apps/api/src/trading_platform/jobs/repository.py` (excluded from `claim_next` and `recover_expired_leases`).
`tests/integration/test_rust_owned_jobs_postgres.py` holds claim and recovery behavior equal for canonical and odd payloads.

**Consequence:** a Coinbase backfill runs only while `agici-worker` runs. `scripts/dev.ps1` and `scripts/dev.sh` now start it (building it on first use if Rust is installed). Nothing else does.

## 3. How to verify (run these; all passed at the end of the session)

```powershell
# Rust (needs the migrated database; AGICI_REQUIRE_DB=1 turns "no database" into a failure)
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
$env:AGICI_REQUIRE_DB = "1"; cargo test --workspace      # 65 tests

# Build the extension and the worker binary (needed by the Python differential/black-box tests)
cargo build --release -p agici-worker
$env:VIRTUAL_ENV = "$PWD\apps\api\.venv"
cd crates\agici-py; uvx maturin@1.16.0 develop --uv --release; cd ..\..

# Python
cd apps\api
uv run ruff check .; uv run ruff format --check .; uv run mypy src
uv run pytest tests/differential tests/contract -q
uv run pytest tests/integration/test_rust_owned_jobs_postgres.py tests/integration/test_jobs_postgres.py tests/integration/test_rust_worker_process_postgres.py -q
```
The extension build takes ~1.5 to 2.5 minutes. **Rebuild it after any change in `crates/`** or the Python differential tests exercise stale code. CI: `.github/workflows/rust.yml`; its Ubuntu, Windows, differential, and PostgreSQL jobs all passed on GitHub on 2026-12-02. The PostgreSQL job runs the DB-backed tests and fails on any skip.

Stabilization verification on 2026-11-30: Rust format/clippy/workspace tests passed (65 passed, 1 ignored opt-in
live test); Rust differential and process tests passed (69); the full backend passed (6,759 passed, 10 skipped);
Ruff and mypy passed; frontend lint, typecheck, all 1,843 Vitest tests, production build, bundle secret scan, and
OpenAPI drift passed. The optional fully seeded Playwright rerun was not completed because Windows exhausted its
paging file before the public Coinbase import; do not count it as passed.

GitHub verification on 2026-12-02 for PR #27: Backend, Frontend, Integration, both Rust unit-test platforms, both
Rust-vs-Python differential platforms, and Rust with PostgreSQL all passed on runtime head `cb8f9617`; every workflow
was then dispatched again and passed on final documentation head `ea44a474`. Integration confirmed that stopping the
background API/worker prevents the `setup-uv` cache-prune timeout. PR #27 was reviewed and rebase-merged into `main`
at `0b48b72a`. A clean-main `cargo test --workspace --locked` smoke run passed 65 tests with the one opt-in live
Coinbase test ignored. This does not authorize LIVE or replace the uncompleted fully seeded local run.

## 4. Gotchas learned the hard way

* PyO3 hooks that call a server living in the same Python process must release the GIL (`py.detach`), or every request times out. See `crates/agici-py/src/backfill_job.rs`.
* Rust and Python must not both own a job; ownership by payload is all-or-nothing per job (see D).
* Parquet files from Rust and Python are **compatible, not byte-identical** (different writer metadata and compression). Reads dedupe; raw `.json.gz` artifacts are content-addressed by the body hash, so names match but stored sizes differ.
* sqlx queries are runtime-checked (no build-time database). Use `sqlx::AssertSqlSafe` only for strings built from constants.
* ruff line length is 100 in tests too. mypy is run as `uv run mypy src` (running it on whole `tests/` shows older unrelated errors).
* `Cargo.lock` is committed intentionally; CI uses `--locked`.
* Major dependency version changes need an ADR (AGENTS.md).

## 5. Open items, in rough priority order

1. **Resolved 2026-12-02: commit, review and merge.** PR #27 was rebase-merged into `main`; the migration, CI cleanup and final evidence are `3307af27`, `f0a633dd` and `0b48b72a` on `main`.
2. **Resolved 2026-12-02: GitHub CI.** All eight PR checks passed on the latest head, including Ubuntu, Windows, differential, PostgreSQL, Backend, Frontend, and Integration coverage.
3. **Resolved 2026-11-30: full local verification after the claim change.** See section 3 and ADR-0097.
4. **Resolved 2026-11-30: odd payload ownership.** Rust claims only the canonical M4.83 grammar; anything else falls back to Python at queue ownership instead of reaching the Rust parser.
5. **Gaps not ported (still Python):** `record_gaps`/gap detection, compaction (`supersede_files`), the gap repair job, the Alpaca provider and session classifier, live runtime, indicators, everything else. The next migration targets are the owner's call (their primary driver for the rewrite is still unrecorded in ADR-0090).
6. **Not covered by tests:** the disk guard actually pausing a run (needs 1 GiB), a failing raw-artifact store (the note names a Rust error class, Python names its own), concurrent coverage extension (a race in both languages).
7. **Graceful stop.** `dev.ps1` hard-kills the Rust worker; the worker supports a graceful stop (Ctrl+C / Ctrl+Break, SIGTERM). Lease recovery requeues interrupted jobs.

## 6. Owner housekeeping (do not do these without being asked)

* Delete `D:\backend-test.log` and `D:\ci-integration.log` (a safety check blocked deleting them).
* Rotate the old `transfer/` credentials (`transfer/dot-env.backup`, `postgres_password.local.backup`): they are committed in git history.
* Run `claude auth login` (Claude Code CLI).
* Dev-dependency pnpm advisories are unfixed.

## 7. Quick map

* `docs/decisions/ADR-0090..0097` rationale, results, remaining work. `docs/evidence/` older evidence.
* `crates/*` Rust workspace (root `Cargo.toml`). `apps/api/tests/differential/*` the Rust-vs-Python tests.
* `apps/api/tests/integration/test_rust_worker_process_postgres.py` and `test_rust_owned_jobs_postgres.py` black-box tests of the compiled worker.
* Env switches: `AGICI_TIMESTAMPS_IMPL=rust` (timestamp port), `AGICI_REQUIRE_DB=1` (DB tests must not skip), `AGICI_RUST_WORKER=<path>` (binary for tests), `AGICI_COINBASE_BASE_URL` (test hook for the worker), `JOB_LEASE_SECONDS`, `DATA_ROOT`, `MARKET_DATA_MAX_LOCAL_GB`.
