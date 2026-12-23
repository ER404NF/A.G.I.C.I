# Local start

Source: `spec/milestones/M01.md` M1.3 (repository layout reserves this
file), consolidating the root [`README.md`](../../README.md)'s quick
starts into a single step-by-step runbook with troubleshooting.

**Status:** every step below has been run for real against a local
PostgreSQL 18 (Docker itself is not installed in the development
environment, so the Compose path is the one unverified variant — any
PostgreSQL matching `.env.example`'s `POSTGRES_*` settings works).

**Shortcut:** `scripts/bootstrap.sh` / `scripts/bootstrap.ps1` perform
steps 2, 5 and the dependency installs for you (add `--dry-run` /
`-DryRun` to preview).

## 1. Prerequisites

Git, Python 3.13 + `uv`, Node.js 24 LTS + `pnpm` 12, and (optional for
now) Docker — see root `README.md` section 3 for links.

## 2. Configuration

```bash
cp .env.example .env
```

Create the one secret file `Settings` requires at minimum:

```bash
mkdir -p secrets
# Use a real, random password when PostgreSQL is actually involved —
# any non-empty content satisfies Settings' fail-fast check for
# steps that don't touch the database (e.g. running the API alone).
echo -n "change-me" > secrets/postgres_password
```

`secrets/` is gitignored (`.gitignore`, M1.4.1) — this file must never
be committed.

## 3. Backend: install and test

```bash
cd apps/api
uv sync --locked --extra analytics-foundation
uv run pytest -q
uv run ruff check .
```

(Current pass/skip counts drift every batch — see the latest entry in
`docs/evidence/M01.md` rather than a hardcoded number here.)

## 4. Run the API (verified)

```bash
uv run uvicorn trading_platform.main:create_app --factory --reload
```

On Windows keep `--reload`: without it plain `uvicorn` uses an event loop the database driver
cannot run on, and `/health/ready` reports the database as `error`. To run without reloading, use
`uv run trading-platform api` instead.

Then, in another terminal:

```bash
curl http://127.0.0.1:8000/health/live       # {"status":"ok"}
curl http://127.0.0.1:8000/api/v1/system/info
curl http://127.0.0.1:8000/health/ready      # 503 today — expected, see below
```

## 5. PostgreSQL, owner account, worker

```bash
docker compose up -d postgres          # or start your own PostgreSQL
cd apps/api
uv run alembic upgrade head            # applies the initial schema migration
uv run trading-platform create-owner --email you@example.com
uv run trading-platform doctor         # expect Overall: PASS
uv run trading-platform worker         # separate terminal: background jobs
```

Your own PostgreSQL must already have the database and the login role that `.env` names
(`POSTGRES_DB`, `POSTGRES_USER`, the password in `POSTGRES_PASSWORD_FILE`); neither the bootstrap script
nor the application creates them, and the role needs no `CREATEDB`. The Compose service creates both on
first start. Relative paths in `.env` (`./data`, `./config/data_sources.yaml`, `./secrets/...`) start at the
repository root, whatever directory a command runs from (fixed 2026-11-03; before that
`uv run --directory apps/api alembic upgrade head` failed on a fresh checkout).

`GET /health/ready` returns 200 once the database is reachable and at the
migration head; it is 503 otherwise (wrong password, no server, or an
un-migrated database). See `docs/runbooks/database-reset.md` for reset and
backup.

## 6. Frontend

```bash
pnpm install --frozen-lockfile
pnpm dev:web       # http://127.0.0.1:5173 (proxies /api/v1 to :8000)
```

Sign in with the owner from step 5. For plain-HTTP local development the
API needs the development cookie settings (a `__Host-` cookie requires
HTTPS): set `SESSION_COOKIE_NAME=trading_session_dev` and
`SESSION_COOKIE_SECURE=false` in `.env`. `scripts/dev.sh` /
`scripts/dev.ps1` start the API, worker and frontend together.

## Troubleshooting

- **`ValidationError: POSTGRES_PASSWORD_FILE does not exist`** — you
  skipped step 2. `Settings` fails fast rather than silently defaulting
  a database password (M1.6.2).
- **`GET /health/ready` returns 503** — the database is unreachable or
  not at the migration head (step 5); `doctor` says which.
- **Login works but logout / job submit return 403 `CSRF_INVALID`** —
  the browser's `Origin` must match `APP_FRONTEND_ORIGIN`
  (default `http://127.0.0.1:5173`, where Vite binds).
- **CORS errors from a browser client** — CORS is only registered when
  `APP_ENV=development` (M1.10); confirm `.env`'s `APP_ENV` value.
- **`uvicorn: error: ... create_app`** — the `--factory` flag is
  required; `main.py` has no module-level `app` object (see
  `README.md` section 9 for why).

## References

`README.md` sections 3-11; `docs/evidence/M01.md` (M1.5.3/M1.21
batches); `docs/runbooks/database-reset.md`,
`docs/runbooks/migration-failure.md`.

## Full-container mode (unverified: needs Docker)

```bash
docker compose config                       # the file as Compose understands it
docker compose up --build                   # postgres, migrate (one-shot), api, worker
docker compose --profile web up --build     # ... and the Vite dev server on 127.0.0.1:5173
```

Ports are published on `127.0.0.1` only. The containers use the development session cookie
(`trading_session_dev`, not Secure) because the stack is plain HTTP. Provider keys come from `.env` when it
exists; the database password is the `secrets/postgres_password` file. This mode has not been run on the
development host (no Docker): treat the first run as the check, and record any deviation in
`docs/evidence/OWNER-ACTIONS.md` row 4.
