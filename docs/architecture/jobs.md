# Background jobs architecture

Source: `spec/milestones/M01.md` M1.15 (Background jobs without
Redis), M1.49 (`ADR-0003`). M1.3-reserved (repository layout, exact
target).

## Model

No Redis. PostgreSQL is the queue, coordinated via
`SELECT ... FOR UPDATE SKIP LOCKED` — PostgreSQL's own documentation
names this pattern for exactly this "queue-like table with multiple
consumers" case. See `ADR-0003` for the full alternatives-considered
reasoning (Redis/Valkey/NATS/Kafka were all rejected for now, not
permanently).

```text
enqueue (job_type, payload, idempotency_key?)
    -> queued
    -> claimed by a worker (SKIP LOCKED, leased)
    -> running
    -> succeeded | failed (requeued if retry-safe and attempts remain)
```

## What is built

- `jobs/schemas.py` - the pure state machine (`JobStatus`,
  `can_transition`, `can_requeue_after_lease_expiry`) plus the public
  `JobOut` / `SelfTestRequest` API models (`payload` is never returned).
- `jobs/queue.py` - the producer-facing `JobQueue` protocol
  (`enqueue` / `get` / `cancel`) and `PostgresJobQueue`. Feature code
  depends on the protocol, not on SQL. It never commits; the caller's
  transaction does (so an enqueue and its `job.created` audit row are
  atomic).
- `jobs/repository.py` - the SQL: `FOR UPDATE SKIP LOCKED` claim (best
  `priority`, then oldest), lease-guarded `complete` / `renew_lease` /
  `fail_or_retry` (a worker that lost its lease cannot overwrite the
  outcome), `INSERT ... ON CONFLICT DO NOTHING` idempotency against the
  partial unique index, and the expired-lease recovery scan: a
  retry-safe job with attempts left is requeued once, everything else
  **fails closed** (`LEASE_EXPIRED_UNSAFE` / `LEASE_EXPIRED`) for manual
  inspection.
- `jobs/handlers/` - a static registry (`HANDLERS`); a job type is never
  resolved by importing a name from a payload. `system.self_test` echoes
  its message and the worker id (M1.15.4).
- `jobs/worker.py` + `trading-platform worker` - one job at a time,
  lease renewal while a handler runs, retry with exponential backoff only
  for retry-safe handlers, unknown types fail closed, and SIGINT/SIGTERM
  stop claiming new work: the running job gets
  `WORKER_SHUTDOWN_GRACE_SECONDS`, then a retry-safe job is released to
  `queued` and anything else fails closed as `INTERRUPTED` (M1.40).
- Routes: `POST /api/v1/jobs/self-test` (owner + CSRF, optional
  `Idempotency-Key`) and `GET /api/v1/jobs/{id}` (owner; `JOB_NOT_FOUND`).

## Verification

`tests/integration/test_jobs_postgres.py` runs every M1.44 case against a
real PostgreSQL in a throwaway schema (skipped when no database is
reachable), plus worker success / retry / interruption tests.

## Known limits

One worker process, one job at a time (M1.15.5 "initially"); no HTTP
route for cancelling a job (not in M1.5.4's list); retry timing uses the
worker's clock.
