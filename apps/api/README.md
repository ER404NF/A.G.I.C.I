# Trading Platform — backend

FastAPI + SQLAlchemy 2.0 (async, psycopg 3) + Alembic, Python 3.13
(M1.5). See the root [`README.md`](../../README.md) and
[`docs/PROGRESS.md`](../../docs/PROGRESS.md) for overall project
status.

## Commands

```bash
uv sync --locked --extra analytics-foundation   # install deps (see note below)
uv run pytest -q                                # unit + integration + contract tests
uv run ruff check .                             # lint
uv run ruff format --check .                    # format check
uv run mypy src                                 # typecheck
uv run trading-platform doctor                  # environment/dependency health report
uv run trading-platform api --reload            # run the API locally
uv run alembic upgrade head                     # apply migrations (needs a real PostgreSQL)
```

`--extra analytics-foundation` is required, not optional — a plain
`uv sync --locked` uninstalls `duckdb`/`pyarrow`/`pytz`, which
`tests/integration/test_parquet_duckdb_foundation.py` (M1.35) needs
just to collect. `scripts/check.sh`/`check.ps1` (from the repo root)
run the full mandatory check sequence, backend and frontend, in one
command.

## Structure

- `src/trading_platform/main.py` — the FastAPI application factory
  (`create_app()`), lifespan, middleware, error handlers.
- `src/trading_platform/cli.py` — the `trading-platform` CLI
  entrypoint (`api`, `config-check`, `data-source-check`, `db-check`,
  `export-openapi`, `doctor`).
- `src/trading_platform/core/` — settings, logging, security
  primitives, clock/ID contracts, HTTP client/retry policy.
- `src/trading_platform/db/` — the async engine/session factory and
  ORM models (`users`, `auth_sessions`, `audit_events`, `jobs`).
- `src/trading_platform/health/` — liveness/readiness.
- `src/trading_platform/data_sources/` — the M0 provider registry and
  its adapters; the only place allowed to talk to external data
  providers (see `docs/architecture/data-boundaries.md`).
- `src/trading_platform/jobs/`, `audit/`, `observability/` — the job
  state machine, audit-event construction, and the OpenTelemetry hook.
- `migrations/` — Alembic environment and versioned schema migrations.
- `tests/{unit,integration,contract}/` — see each test file's own
  docstring for what it covers and why.

## What's real vs. stubbed today

No PostgreSQL is reachable in this development environment (no
Docker). The initial migration
(`migrations/versions/d0c468fe56d4_initial_schema.py`) is written and
verified offline (`alembic upgrade head --sql`), and the database
engine is wired into `main.py`'s lifespan for a real `/health/ready`
probe — but neither has ever run against a live database. `auth/` and
`jobs/`'s queue/worker code don't exist yet (M1.8.1, M1.15) — both
need real database tables to read and write against. See
`docs/evidence/M01.md` for exactly what's verified and how.
