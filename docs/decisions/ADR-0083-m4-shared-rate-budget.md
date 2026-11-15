# ADR-0083 --- M4: one rate-limit budget shared by every process, kept in PostgreSQL

Status: Accepted (foundation closeout pass 2, 2026-11-05; M4.85)

Date: 2026-11-05

## Context

M4.85 asks for ONE budget per provider "shared by every caller": priorities P0 active-chart gap repair, P1
user backfill, P2 watchlist latest refresh, P3 background completeness; a 429 must be honoured centrally with
no retry storm; Alpaca's documented historical limit is 200 requests a minute and the application's own budget
is 180. `ratelimit.RateLimitBudget` implements that, but in ONE process's memory. The worker, the API's live
runtime, a second worker and a manual `market-data backfill --execute` each created their own (the worker's
backfill job created none at all), so together they could send several times the limit, and a 429 seen by one
did not slow down the others.

## Source requirements

`spec/milestones/M04.md` M4.85 (rate-limit coordinator, priorities, 429 behaviour, 180 of 200), M4.67 (the API
process and the worker process are separate processes).

## Decision

1. **The budget lives in PostgreSQL** (`marketdata/shared_ratelimit.py`, tables `provider_rate_events` and
   `provider_rate_blocks`, migration `a1c3e5f70025`). PostgreSQL is already the one thing every process
   shares (the lease, the job queue). No new service, no Redis (M4.66 rules those out for the bus, and the same
   reasoning holds here).
2. **A grant is one transaction under a per-provider advisory lock**: delete the expired rows, read the block,
   sum the window, insert the event. Two processes can never both take the last slot.
3. **The database clock decides** (`clock_timestamp()`): the processes need no synchronised clocks.
4. **A 429 blocks every caller.** `note_rate_limited` writes `blocked_until` (never shortening one another
   process set); every `acquire` for that provider waits it out, whatever its priority. When the provider
   gives no wait, 5 seconds are used: a cautious default, not a provider fact.
5. **Priorities are reserves, not queues.** A lower priority is granted only while enough of the window stays
   free for the ones above it: P0 0%, P1 5%, P2 15%, P3 30% of the budget. A queue would need the callers to
   see each other; a reserve works across processes with no coordination beyond the table.
6. **Every attempt draws a token, retries included.** `run_backfill` acquires inside the retried call, so a
   provider that keeps answering 429 or 5xx is not hit by an unmetered retry loop.
7. **The application budget is 90% of the recorded limit** (`SOURCE_LIMITS.historical_requests_per_minute`):
   180 for Alpaca (the spec's number), 540 for Coinbase (its documented 10 requests per second is 600). A
   provider with no recorded limit (Yahoo) gets no budget: there is nothing to share.

## Alternatives considered

* A file lock or a local socket: breaks as soon as a process runs elsewhere.
* Per-process budgets divided by the number of processes: needs to know how many there are.
* Row-per-slot token buckets: more writes for the same guarantee.

## Consequences

* Every request costs one short transaction (about a millisecond on the local database). The providers allow
  hundreds of requests a minute, so this is invisible next to the HTTP call it gates.
* Acquiring a slot needs the database. A job that cannot reach it cannot fetch either (it records its result
  there), so nothing new fails.
* The live WebSocket connection attempts are not metered by this budget: they are not requests against the
  REST limit, and the manager already backs off its own 429s.
