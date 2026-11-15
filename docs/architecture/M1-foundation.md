# M1 foundation — architecture overview

Source: `spec/milestones/M01.md` (M1.0 "Objective" through the sections
listed below). This is an overview of the backend foundation M1 has
built so far, not a restatement of the milestone itself — see
`docs/PROGRESS.md` for exact status and `docs/evidence/M01.md` for how
each piece was verified.

## Why this layer exists

M1's job is to give every later feature (auth, jobs, market data,
strategies, AI, broker execution) one consistent foundation to build
on, so those features don't each reinvent configuration, logging,
error handling, or health reporting differently. Nothing in this layer
does feature work itself — it is deliberately boring, load-bearing
infrastructure.

## The pieces, and where they live

- **Configuration** (`core/config.py`, M1.6) — `Settings` is the single
  typed boundary; nothing else reads `os.environ`/a dotenv value
  directly. Fails fast at construction time for invalid combinations
  (production + debug, production + insecure cookies, a `__Host-`
  cookie name without Secure, a malformed field) rather than at first
  use.
- **Logging** (`core/logging.py`, M1.19) — structured JSON logging,
  `LogEvent` catalog of required event families, and secret redaction
  (`_SECRET_FIELD_MARKERS`) applied to every log record, not just ones
  a developer remembers to sanitize manually.
- **Error envelope** (`api/errors.py`, `main.py`'s exception handlers,
  M1.17) — every API error uses one schema (`code`/`message`/
  `request_id`/`details`), never a raw stack trace or framework
  default page.
- **Request correlation** (`main.py`'s `RequestContextMiddleware`,
  M1.18) — every request gets a `request_id`, bound to logging context,
  echoed in the response header and the error envelope.
- **Health/readiness** (`health/`, M1.21) — `/health/live` never makes
  an external call; `/health/ready` checks the M0 registry, the local
  data root, the database (a real `SELECT 1` probe against
  `main.py`'s lifespan-created engine, M1.7.3) and `migrations`
  (`alembic_version` compared with the scripts' head,
  `db/migration_status.py`). Ready (200) only when all pass.
- **Authentication and authorization** (`core/security.py`, `auth/`,
  M1.8/M1.9) - opaque server-side sessions, Argon2id, CSRF, the
  `require_owner` boundary; see `auth.md`.
- **Clock and IDs** (`core/clock.py`, `core/ids.py`, M1.16) — one
  `Clock` abstraction (never bare `datetime.now()`), opaque UUIDs for
  every externally-visible identifier.
- **Rate limiting** (`core/rate_limit.py`, M1.22) — an explicit-policy,
  single-process limiter, with its own single-process limitation
  documented rather than hidden.
- **Audit events** (`audit/service.py`, M1.23) - event construction and
  secret-scrubbing; persisted in the same transaction as the state
  change by `auth/service.py`, `jobs/router.py` and `create-owner`.
- **Observability hook** (`observability/telemetry.py`, M1.20) — an
  `OTEL_ENABLED`-gated OpenTelemetry hook that is a true no-op when
  disabled and never lets a telemetry failure crash the app (M1.52).
- **Background jobs** (`jobs/`, M1.15) - PostgreSQL-backed queue,
  lease-based worker, `system.self_test`; see `jobs.md`.
- **WebSocket** (`api/system_ws.py`, M1.14) - authenticated
  `WS /api/v1/ws/system` with a versioned hello, heartbeat and ping.
- **M0 registry integration** (`data_sources/registry.py`,
  `config_loader.py`, M1.33) — M1 readiness parses the M0 provider
  registry; M1 never bypasses it.

## What this layer deliberately does not do

It contains no product features: no market data ingestion, strategies,
brokers or trading - those are later milestones. The single-process
limits (in-memory login rate limiter, one worker, one API process) are
documented where they live and must be revisited before any multi-process
or public deployment. `apps/web` is a full React/Vite frontend with a
typed API client, real login/session/job flows and Playwright E2E - see
`docs/PROGRESS.md` and `docs/evidence/M01.md` for the current status.
