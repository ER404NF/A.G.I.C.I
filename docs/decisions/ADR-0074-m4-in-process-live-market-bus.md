# ADR-0074 --- M4: live market data fans out through one in-process bus owned by one process

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

Provider sockets have symbol and connection budgets; two processes each opening them would double the subscriptions and every write.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'single-owner lease'; 'browser socket one per app'.

## Decision

1. `MarketDataBus` fans messages out inside the API process; subscriptions are resolved per request by the WebSocket handler, and the default resolver refuses everything (no implicit sources).
2. Exactly one process owns the provider sockets: a PostgreSQL session advisory lock on a dedicated connection (`marketdata/lease.py`); a dead owner releases it with its connection.
3. The browser holds one socket for the whole app (`api/market-socket.ts`), reference-counted per subscription.

## Alternatives considered

* A message broker (Redis, NATS): another service to run for a single-user deployment.
* One socket per chart: breaks the provider's budget.

## Consequences

A multi-process deployment needs a shared bus; the always-on service that owns the lease is CLOSEOUT 04-03.

## Security/risk impact

Subscriptions are authorized per request; no provider credential reaches the browser.

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

More than one API process; a second consumer of the live data.

## Verification sources

`marketdata/bus.py`, `marketdata/lease.py`; `tests/integration/test_market_data_ws.py`; `apps/web/src/api/market-socket.test.ts`.
