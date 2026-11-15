# ADR-0003 --- No Redis in M1

Status: Accepted

Date: 2026-09-13

## Context

The job queue and any future caching/event-bus need needs a backing
store. Redis is the conventional choice, but this is a one-node,
zero-budget prototype where PostgreSQL is already a mandatory dependency.

## Source requirements

`spec/milestones/M01.md` M1.1.2, M1.49 (ADR-0003).

## Decision

Do **not** require Redis in M1. Use PostgreSQL for the job queue,
coordinated via `SELECT ... FOR UPDATE SKIP LOCKED`
(https://www.postgresql.org/docs/18/sql-select.html) — PostgreSQL's own
documentation identifies `SKIP LOCKED` as useful for exactly this
"queue-like table with multiple consumers" pattern.

## Alternatives considered

Redis (or Valkey/NATS/Kafka) from the start — rejected for now. Adding
Redis now would introduce a second persistence/availability/backup
dependency for a one-node prototype that doesn't yet need the throughput
Redis would justify.

## Consequences

An internal `EventBus`/`JobQueue` abstraction must exist so a real queue
technology can replace the PostgreSQL implementation later without
changing feature code (M1.1.2).

## Security/risk impact

None — PostgreSQL is already the trusted, credentialed data store;
adding no second store reduces (not increases) the credential/attack
surface for M1.

## Migration/rollback

Swap the `JobQueue` implementation behind its abstraction once measured
load justifies a dedicated queue technology.

## Revisit trigger

If measured job/cache throughput exceeds what a single PostgreSQL
instance can serve, or a real pub/sub fan-out requirement emerges that
`LISTEN`/`NOTIFY` and polling can't reasonably satisfy.

## Verification sources

`spec/milestones/M01.md` M1.1.2; PostgreSQL 18 docs on `SKIP LOCKED`.
