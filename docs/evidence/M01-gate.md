# M1.53 Definition of Done - gate-by-gate status

Source: `spec/milestones/M01.md` M1.53. Legend: **PASS** = verified by a
command/test run in this environment; **PASS\*** = verified with a caveat
stated in the last column; **OPEN** = not verified here.

Verification environment: Windows 11, Python 3.13, Node 24, local
PostgreSQL 18 (native install, not Docker), Chromium via Playwright.
Nothing has been run on GitHub Actions or Docker.

## Repository / reproducibility

| Gate | Status | Evidence / caveat |
|---|---|---|
| Repository tree matches the documented architecture | PASS | `tests/contract/test_m1_3_repository_layout.py` asserts every M1.3 path, now including `observability/request_context.py` (moved from `main.py` 2026-11-03, ADR-0069; CLOSEOUT 01-01). |
| Python dependency lock committed | PASS\* | `apps/api/uv.lock` exists and `uv sync --locked` passes. **Nothing in this repo is committed yet** - the lock files are untracked working-tree files until the owner commits. |
| pnpm lock committed | PASS\* | `pnpm-lock.yaml` exists; `pnpm install --frozen-lockfile` passes. Same "not yet committed" caveat. |
| Exact package-manager version pinned | PASS | `packageManager: pnpm@12.4.1` in root `package.json`; `test_m1_2_1_pnpm_version_pin.py`. |
| No secret/data payload tracked by Git | PASS | `git ls-files secrets data` is empty; `git check-ignore` confirms `.env` and `secrets/*` are ignored; a scan for the dev owner password and the local DB password across the tree (excluding `secrets/`) found nothing; `test_m1_4_1_gitignore.py`. |
| Clean bootstrap documented for Windows and Linux/WSL | PASS\* | README sections 4/5/7-11, `docs/runbooks/local-start.md`, `scripts/bootstrap.{sh,ps1}` (dry-run and real steps run). Not executed on a truly clean checkout or on Linux. |

## Configuration

| Gate | Status | Evidence / caveat |
|---|---|---|
| Development config loads | PASS | `test_config.py`; `trading-platform doctor` against the real `.env`. |
| Test config loads | PASS | `settings_factory(app_env="test")` used across the suite. |
| Invalid production config fails | PASS | `test_config.py` (debug on / insecure cookies / `__Host-` without Secure all raise). |
| Secret values load from file | PASS | `DatabaseSettings` reads `POSTGRES_PASSWORD_FILE`; live DB connection uses it. |
| M0 registry parses through the typed loader | PASS | `data-source-check`, `/health/ready` `data_source_registry: ok`. |

## Database

| Gate | Status | Evidence / caveat |
|---|---|---|
| Compose stack matches M1.24 (postgres, api, worker, web profile; loopback ports; health-gated startup) | PASS\* | `tests/contract/test_docker_files.py` (17 tests, break-checked 7/7 on `compose.yaml` and 4/4 on the Dockerfile; run 2026-11-03), `compose.yaml` validates against the compose-specification JSON schema (0 errors), base-image tags confirmed in their registries. **Not run**: `docker compose config` / `up --build` (no Docker): OWNER-ACTIONS 4. |
| PostgreSQL 18 starts with healthcheck | PASS\* | Native PostgreSQL 18 runs and `pg_isready`-equivalent probes pass; `compose.yaml`'s healthcheck and `docker compose up` were **not** run (no Docker). |
| Alembic empty DB -> head succeeds | PASS | Scratch database: 0 tables -> 5 -> `d0c468fe56d4 (head)`; also run by `bootstrap`. |
| Downgrade test succeeds for the initial migration | PASS | Same scratch run: downgrade base leaves only `alembic_version`; re-upgrade OK. |
| Backup can be restored into a new DB | PASS | `pg_dump -Fc` -> `pg_restore` into a scratch DB; row counts and `alembic_version` identical. |
| API uses SQLAlchemy 2.0 style + psycopg 3 | PASS | `db/engine.py` (`postgresql+psycopg`, async), `test_engine.py`. |

## Authentication / security

| Gate | Status | Evidence / caveat |
|---|---|---|
| Owner created by CLI only | PASS | `create-owner`; no register route (OpenAPI has none); live run. |
| Argon2id password hash verified | PASS | `test_security.py`, `test_m1_security.py`, `test_password_hashing_has_not_been_weakened_for_latency`; DB row has `$argon2id$`. |
| Raw password never stored | PASS | Audit/metadata assertions in `test_service.py` / `test_cli.py`; DB inspection after live runs. |
| Raw session token never stored | PASS | `auth_sessions` has only `session_token_hash` (M1.43 #4); service test asserts the stored value is the peppered SHA-256. |
| Production session cookie Secure + HttpOnly + SameSite | PASS | `test_m1_security.py` with `app_env=production`, AND live (2026-11-03): the API started with `SESSION_COOKIE_NAME=__Host-trading_session` + `SESSION_COOKIE_SECURE=true`, the whole `auth-flow.spec.ts` + `auth-redirect.spec.ts` run in real Chromium: 11 passed, including test 5 asserting the cookie is HttpOnly, SameSite=Strict, Path=/, Secure and host-only. The auth-status checks now ask from inside the page (`page.request` never sends a Secure cookie over http and would have passed 'refused' for nothing). |
| Logout revokes the server session | PASS | Contract test #8 + E2E scenario 8 + live DB check (`revoked_at` set, replay -> 401). |
| Expiry works | PASS | Idle and absolute expiry tests; absolute deadline never extended. |
| CSRF blocks missing/invalid mutation requests | PASS | Contract test #10-11, route tests, E2E (logout/job submit succeed only with the token). |
| API authorization cannot be bypassed by frontend changes | PASS | Every protected route uses server dependencies; owner/anonymous/non-owner tests; E2E hits the API directly with/without cookies. |
| Captured logs contain no seeded secret value | PASS | `test_logs_do_not_contain_password_or_session_token` (M1.43 #15), `SecretRedactionFilter` tests. |

## API / contracts

| Gate | Status | Evidence / caveat |
|---|---|---|
| `/health/live` works without provider network calls | PASS | `check_liveness` does no I/O; p95 test. |
| `/health/ready` validates mandatory dependencies | PASS | Database + migrations + registry + data root; live: 200 when healthy, 503 otherwise. |
| All business endpoints under `/api/v1` | PASS | `tests/contract/test_m1_5_4_api_prefix.py` checks every public OpenAPI path (only `/health/*` is unversioned), that the M1.5.4 route list exists, and that no register/signup route exists. The WebSocket path is covered by `test_system_ws.py`. |
| All errors use the standard envelope | PASS | `test_errors.py`, `test_main.py`; 401/403/404/422/429/500 all asserted. |
| Request ID returned and logged | PASS | `test_main.py` (header echo/replace), logging context tests. |
| OpenAPI exports deterministically | PASS | Two consecutive exports are byte-identical and equal the committed `packages/contracts/openapi.json`. |
| TypeScript schema generated from OpenAPI | PASS | `pnpm api:generate`. |
| Schema drift check passes | PASS | `scripts/check-api-contract-drift.mjs`, also in `check.{sh,ps1}` and `integration.yml`. |

## Worker / jobs

| Gate | Status | Evidence / caveat |
|---|---|---|
| Self-test job enqueues | PASS | Route tests + live + E2E. |
| Worker claims with `SKIP LOCKED` | PASS | `repository.claim_next`; `test_one_job_two_workers_exactly_one_claims_it` (B skips A's uncommitted lock). |
| Concurrent claim invariant passes | PASS | 8-way concurrent claim of 3 jobs leased exactly 3 distinct jobs. |
| Idempotency key duplicate test passes | PASS | Sequential and 6-way concurrent submissions -> one row. |
| Lease expiry / recovery test passes | PASS | Requeued once; non-retry-safe and exhausted jobs fail closed; stale worker cannot overwrite. |
| Worker shuts down gracefully | PASS | Interruption tests (retry-safe released / non-retry-safe failed closed / finishes within grace) plus, since 2026-11-03, a real process: `tests/integration/test_worker_process_postgres.py` starts `trading-platform worker` against a throwaway schema, waits until it has completed a job, sends `CTRL_BREAK_EVENT` (new process group) and requires exit status 0 inside 15 s (break-checked 2/2: without SIGBREAK the process dies with 3221225786). `CTRL_C_EVENT` cannot be delivered to a new process group; SIGTERM on POSIX is the same handler and is not run on this host. |

## Frontend

| Gate | Status | Evidence / caveat |
|---|---|---|
| React app builds | PASS | `pnpm build`. |
| Strict TypeScript check passes | PASS | `pnpm typecheck` (`tsc -b`). |
| Invalid login E2E passes | PASS | Playwright scenario 2. |
| Valid login E2E passes | PASS | Scenarios 3-4. |
| Protected route E2E passes | PASS | `auth-redirect.spec.ts` + scenario 9. |
| Logout E2E passes | PASS | Scenario 8. |
| System WebSocket hello works | PASS | E2E `WebSocket:` scenario (protocol v1 shown in Chromium) + live client. |
| No auth token in localStorage/sessionStorage | PASS | `no-web-storage.test.ts` scans all of `src/`; E2E shows the session cookie is invisible to `document.cookie`. |

## Quality

| Gate | Status | Evidence / caveat |
|---|---|---|
| Ruff lint / format check | PASS | `scripts/check.sh`. |
| mypy on required backend modules | PASS | `uv run mypy src` (the sanctioned scope; `tests/` is not type-checked). |
| pytest unit | PASS | Part of the single `pytest` run. |
| pytest integration against real PostgreSQL | PASS | `test_jobs_postgres.py`, `test_audit_repository.py`, `test_performance_postgres.py` run against PostgreSQL 18 (they skip without a DB). |
| Vitest | PASS | 54 tests, 98.85% statements. |
| Playwright Chromium | PASS | 9/9 against the real API + worker + PostgreSQL. |
| Vite production build | PASS | `pnpm build`. |
| Local `check` script runs all mandatory zero-budget gates | PASS\* | `check.sh` (lint, format, mypy, pytest, web install/lint/typecheck/test/build, drift) passes. It does not run Playwright or the migration check (those need running services; they are in `integration.yml` / `backend.yml`). |

## Not covered by this table

- `.github/workflows/*.yml` have never run on GitHub Actions (OWNER-ACTIONS 5). Checked without it (CLOSEOUT 01-05): the three files match the GitHub workflow schema, every action is pinned to a release tag that exists (GitHub API, 2026-11-03), every `needs`, script and `pnpm` script they name exists, and they ask for read-only repository access: `tests/contract/test_config_file_schemas.py`, 17 tests, break-checked 5/5.
- Docker / `compose.yaml` was never exercised (Docker is not installed here); the files exist and are statically checked (CLOSEOUT 01-03).
- No git commit has been made; the whole tree is uncommitted.
