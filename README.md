# Trading Platform

A paper-first, AI-assisted trading platform covering Turkish (BIST) and
US markets, built to a fixed $0/month operating budget. Implementation
proceeds through milestones M00-M17 defined in `spec/milestones/`, each
gated by an acceptance checklist before the next begins.

# A.G.I.C.I.™

**Open-source AI-assisted financial research and trading platform.**

![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)
![Python](https://img.shields.io/badge/Python-3.13-blue)
![TypeScript](https://img.shields.io/badge/TypeScript-Frontend-blue)
![Status](https://img.shields.io/badge/Status-In_Development-orange)

## 1. Mission

A.G.I.C.I. aims to make financial research, investment analysis, and algorithmic trading tools more accessible through open-source software and artificial intelligence.

The project is designed around a zero-dollar monthly operating budget, reducing dependence on expensive financial data subscriptions and proprietary infrastructure.

## Project Vision

- AI-assisted financial research and investment analysis.
- Turkish and US financial market coverage.
- Self-hosted financial research infrastructure.
- Intelligent market monitoring.
- Portfolio and risk analysis.
- Algorithmic strategy development and backtesting.
- Paper trading and strategy validation.
- Transparent and source-backed AI analysis.

## Development Status

A.G.I.C.I. is under active development through 18 structured engineering milestones, supported by detailed technical specifications, automated testing, and architectural documentation.

Some features are planned or partially implemented. Refer to `docs/PROGRESS.md` for the current implementation status.

## Open Source

A.G.I.C.I. is released under the Apache License 2.0.

Community contributions, bug reports, technical discussions, and feature suggestions are welcome.

The A.G.I.C.I.™ name and branding are governed separately by the project's trademark policy.

---

## 2. Architecture diagram

```
                    ┌─────────────────────────┐
                    │   External data sources  │
                    │ (Alpaca, SEC, FRED, BLS, │
                    │  Treasury, ECB, BIST/KAP/│
                    │  MKK, Coinbase, GDELT,…) │
                    └────────────┬─────────────┘
                                 │  (raw provider models)
                        ┌────────▼─────────┐
                        │  Provider adapters │  apps/api/src/trading_platform/
                        │  (rest/mapper/…)   │  data_sources/providers/*
                        └────────┬─────────┘
                                 │  (mappers, point-in-time timestamps)
                        ┌────────▼─────────┐
                        │ Canonical contracts│  data_sources/contracts.py
                        │ + provider registry│  data_sources/registry.py
                        └────────┬─────────┘
                                 │
                    ┌────────────▼────────────┐
                    │   FastAPI backend (api)  │  apps/api — running, with
                    │   + Postgres + worker    │  PostgreSQL, sessions, jobs
                    └────────────┬────────────┘
                                 │  OpenAPI-generated client
                    ┌────────────▼────────────┐
                    │   React/Vite frontend    │  apps/web — login, shell,
                    │                          │  charts, news, fundamentals;
                    │                          │  real API through a generated client
                    └─────────────────────────┘
```

No feature may call a third-party data source directly — everything
flows through the provider registry. See
[`docs/architecture/data-boundaries.md`](docs/architecture/data-boundaries.md).

## 3. Prerequisites

- Git
- Python 3.13 (pinned in `.python-version`) and [`uv`](https://docs.astral.sh/uv/)
- Node.js 24 LTS (pinned in `package.json`'s `engines` field) and [`pnpm`](https://pnpm.io/) 12 (pinned via `packageManager`)
- Docker (optional for now — only used to run PostgreSQL locally via `compose.yaml`; not required to run the M0 data-source test suite)

Runtime versions above match M1.2.1's baseline table and were last
revalidated 2026-09-13; re-check that table before bumping any of
them.

## 4. Windows quick start (PowerShell)

```powershell
# Backend: install deps and run the test suite
cd apps/api
uv sync --locked --extra analytics-foundation
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
cd ../..

# Frontend workspace
pnpm install --frozen-lockfile
pnpm build:web
pnpm test:web

# Local Postgres (requires Docker Desktop)
docker compose up -d postgres
```

## 5. Linux/macOS/WSL quick start

```bash
make api-sync
make api-test
make api-lint
make api-format
make web-install
make db-up         # requires Docker
```

See [`Makefile`](Makefile) for the full target list.

## 6. Configuration and secrets

Copy `.env.example` to `.env` and adjust values; `.env` is gitignored.
File-based secrets (e.g. `POSTGRES_PASSWORD_FILE`) are read from
`secrets/`, which is gitignored except for `secrets/README.md` — see
that file for the convention. Never commit real credentials; provider
API keys follow the same secret-file pattern once each provider that
needs one is wired up (see `config/data_sources.yaml` for the
provider registry itself, which holds no secrets).

## 7. Database migrations

Alembic is configured (`apps/api/alembic.ini`, `apps/api/migrations/`)
and the four M1 tables (`users`, `auth_sessions`, `audit_events`,
`jobs`) exist as SQLAlchemy models. The initial migration
(`migrations/versions/d0c468fe56d4_initial_schema.py`) is hand-written
and has been **applied to a real PostgreSQL 18** (the app's own tables
plus `alembic_version` were created; `doctor` and `/health/ready` both
report the database at head). With PostgreSQL running (Compose, or your
own matching `.env.example`'s `POSTGRES_*` settings):

```bash
cd apps/api
uv run alembic upgrade head
uv run alembic current
uv run alembic history
uv run alembic downgrade -1
```

`scripts/bootstrap.sh` / `scripts/bootstrap.ps1` do the whole first-time
setup in one go (secret file, Compose Postgres if Docker exists, backend
deps, `alembic upgrade head`, frontend deps); pass `--dry-run` /
`-DryRun` to see the steps without running them.

For a future schema change, autogenerate a new migration against the
real database and review the diff manually before committing:

```bash
uv run alembic revision --autogenerate -m "describe the change"
```

`uv run alembic heads`/`history` and `upgrade head --sql` also work
without a database.

## 8. Creating the owner account

There is no public registration endpoint (M1.8.3). Create the owner
once, with the database migrated:

```bash
cd apps/api
uv run trading-platform create-owner --email you@example.com
```

It prompts for the password without echo (minimum 8 characters), refuses
to create a second owner unless you pass `--recover`, and never writes
the password anywhere (the audit event records only the email). If you
forget the password, run the same command with the same email plus
`--recover`: it resets that account's password and revokes its sessions
(see [`docs/runbooks/lost-session.md`](docs/runbooks/lost-session.md)).

## 9. Running the API

```bash
cd apps/api
uv run uvicorn trading_platform.main:create_app --factory --reload
```

`--factory` is required: `main.py` exposes `create_app()`, not a
module-level `app` instance (a module-level instance would call
`get_settings()` — which fails fast without a real `.env`/secrets —
at *import* time, which M1.5.3 explicitly forbids). Verified directly
in this environment: boots, and `GET /health/live` and
`GET /api/v1/system/info` respond correctly. `GET /health/ready` will
correctly report 503 until PostgreSQL exists (see section 7) — that
is expected, not a bug.

## 10. Running the worker

```bash
cd apps/api
uv run trading-platform worker
```

Polls the PostgreSQL-backed job queue (M1.15), one job at a time, with
lease renewal and crash recovery. Ctrl-C / SIGTERM stops claiming new
jobs and lets the current one finish (or releases it) within
`WORKER_SHUTDOWN_GRACE_SECONDS`. Submit a test job from the UI at
`/dev/system` ("Run self-test job") or via `POST /api/v1/jobs/self-test`.

## 11. Running the frontend

```bash
pnpm install --frozen-lockfile
pnpm dev:web           # http://127.0.0.1:5173, proxies /api/v1 to the backend
```

`pnpm build:web`, `pnpm test:web` (Vitest), `pnpm lint:web` and
`pnpm test:e2e:web` (Playwright Chromium) pass. The login page, session
check, logout and the `/dev/system` self-test job panel all use the real
API. The E2E scenarios that need a backend (login, `/auth/me`, cookie
attributes, job round trip, logout, back-navigation) run when the API
(with `SESSION_COOKIE_NAME=trading_session_dev
SESSION_COOKIE_SECURE=false`, since the suite uses plain HTTP) and the
worker are running and `E2E_OWNER_EMAIL` / `E2E_OWNER_PASSWORD` are
set; otherwise they skip. See [`apps/web/README.md`](apps/web/README.md).

To run the API and frontend together (M1.25.2):

```bash
./scripts/dev.sh    # Linux/macOS/WSL
.\scripts\dev.ps1   # Windows
```

Starts the API, the worker and the frontend dev server together and
stops all three on Ctrl-C. PostgreSQL is not started by this script — run
`scripts/bootstrap.{sh,ps1}` first (or start your own PostgreSQL).

## 12. Tests

```bash
cd apps/api
uv run pytest -q                      # unit + integration + contract tests
uv run ruff check .                   # lint
uv run ruff format --check .          # format check
```

Current pass/skip counts drift every batch — see the latest entry in
[`docs/evidence/M01.md`](docs/evidence/M01.md) rather than a number
hardcoded here, which would just go stale again.

```bash
pnpm test:web           # Vitest unit/integration tests
pnpm test:e2e:web        # Playwright Chromium E2E
pnpm typecheck:web       # tsc -b
pnpm lint:web            # ESLint
```

## 13. OpenAPI / client regeneration

```bash
pnpm api:generate
```

Runs the full M1.11.1 flow end to end (verified): exports the
backend's live OpenAPI schema to `packages/contracts/openapi.json` via
`uv run trading-platform export-openapi`, regenerates
`apps/web/src/api/schema.d.ts` via `openapi-typescript`, and stamps
the required `// GENERATED FILE — DO NOT EDIT MANUALLY` header. Needs
a real `secrets/postgres_password` (any non-empty value) to construct
`Settings`, same as running the API itself.

`./scripts/export-openapi.{sh,ps1}` remain available standalone (the
backend-only half of the same flow) — see ADR-0005. The M1.11.2 drift
test (regenerate + `git diff --exit-code`) is not wired into CI yet.

## 14. Troubleshooting

- `./scripts/check.sh` (Linux/macOS/WSL) or `.\scripts\check.ps1`
  (Windows) — reproduces every mandatory backend *and* frontend CI
  check locally (M1.28.1): backend lint/format/mypy/tests, frontend
  lint/typecheck/tests/build. Both verified to run clean in this
  environment.
- `uv run trading-platform doctor` (from `apps/api`) — real
  configuration/dependency health report (M1.48). Also
  `config-check`, `data-source-check`, `db-check` for individual
  checks. Never prints secret values.
- [`docs/runbooks/local-start.md`](docs/runbooks/local-start.md) —
  step-by-step local setup with troubleshooting; the backend steps are
  all steps verified against a local PostgreSQL 18 (Docker itself is not installed here).
- [`docs/runbooks/database-reset.md`](docs/runbooks/database-reset.md)
  — resetting local Postgres and backup/restore verification (M1.36).
  Documented; not yet re-run against the local PostgreSQL.
- [`docs/runbooks/migration-failure.md`](docs/runbooks/migration-failure.md)
  — recovering from a failed Alembic migration.
- [`docs/runbooks/lost-session.md`](docs/runbooks/lost-session.md) —
  expired sessions, forgotten owner password (`create-owner --recover`),
  signing everyone out, rate-limit and CSRF/Origin troubleshooting.
- For the current, ground-truth status of every milestone item, see
  [`docs/PROGRESS.md`](docs/PROGRESS.md) and
  [`docs/evidence/`](docs/evidence/).

## 15. Data provider boundary (from M0)

All external market/fundamental/macro/news data flows through a single
boundary: canonical contracts (`data_sources/contracts.py`) populated
by provider-specific adapters (`data_sources/providers/*`), selected
through a deterministic, trust-ranked registry
(`data_sources/registry.py`, backed by `config/data_sources.yaml`).
**No feature may call a third-party data source directly.** Every
mapper requires an explicit point-in-time timestamp — nothing is
defaulted to "now." See
[`docs/architecture/data-boundaries.md`](docs/architecture/data-boundaries.md)
and [`docs/architecture/point-in-time.md`](docs/architecture/point-in-time.md)
for the full policy.

---

## For the coding agent

This repository is built from an AI-assisted, milestone-gated coding
handoff. If you are an agent picking up this work:

1. Read `AGENTS.md` first. For GitHub Copilot, repository-wide
   instructions are also under `.github/copilot-instructions.md`, with
   reusable prompts under `.github/prompts/`.
2. The task packets in `spec/tasks/` are decomposition aids. **The
   milestone source in `spec/milestones/` remains authoritative** — a
   task packet must never be used to weaken or omit a source
   requirement, and many milestone sections have no packet at all.
3. Start with the first dependency-satisfied task in
   `spec/tasks/TASK_INDEX.json`, and do not skip milestone acceptance
   gates (`spec/milestones/M0X.md` "Gate" sections).
4. Current build status, decisions, and evidence live in
   `docs/PROGRESS.md`, `docs/decisions/`, and `docs/evidence/` — read
   those before assuming something isn't built yet.

This package also contains: the frozen master research archive;
architecture/contracts/data-source/security/AI/risk/acceptance
summaries; a mutable-dependency re-verification queue; 1,794 bounded
task packets; ADR/evidence templates; and extraction manifest/
traceability files.
