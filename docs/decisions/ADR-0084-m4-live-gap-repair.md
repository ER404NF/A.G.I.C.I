# ADR-0084 --- M4: live-stream gaps are repaired through REST, and closed only on evidence

Status: Accepted (foundation closeout pass 2, 2026-11-06; M4.18, M4.21)

Date: 2026-11-06

## Context

The live manager records a `WS_DISCONNECT` gap when a stream drops and a `SEQUENCE_GAP` when a sequence number
skips (M4.49). Until now nothing looked at those rows again: they stayed `OPEN` for ever, so the chart kept
showing a hole that the provider's REST history could usually fill. M4.18 (Alpaca) says the sequence is
"disconnect, record gap, reconnect, ..., queue closed-minute reconciliation, resolve gap when eligible", that
recent bars can be `WAITING_PROVIDER_WINDOW` on Basic ("never fabricate them"). M4.21 (Coinbase) says "record,
REST repair, reconcile" and, in M4.22, that REST intervals with no ticks may be absent and must not be turned
into fake zero-volume candles.

A live gap is also awkward in one respect: the live rows of Coinbase are in the feed `ws`, the REST history is
in the feed `public_rest`. A backfill resolves gaps only in the feed it writes, so fetching the window would
leave the live gap open even after the bars were stored.

## Source requirements

`spec/milestones/M04.md` M4.18, M4.21, M4.22, M4.85 (the repair is one more caller of the provider budget).

## Decision

1. **One repair job per gap** (`market_data.gap_repair`, retry-safe), run by the worker. The payload is
   `{gap_id, demand}`. Fetching is read-only and storage is content-addressed, so a crashed or repeated run costs
   one more look at the provider.
2. **The window is planned by the planner the API already uses** (`plan_backfill`), widened outward to whole
   buckets. The provider and feed are what the resolver picks for that instrument, never chosen here. If no
   source exists, no adapter exists, or the keys are missing, the gap stays `OPEN` with the reason written on
   it, and that attempt does not count against the provider (`provider_attempts` is not incremented).
3. **The fetch is `run_backfill`** with the shared budget of ADR-0083 at priority P0 when somebody is watching
   the instrument and P3 otherwise, and the disk guard of M4.145.
4. **The gap closes only on evidence read back from the store and the planner**, never assumed from the fetch:
   * still something fetchable missing: stays `OPEN`, tried again;
   * the missing part is newer than the provider's recent-history cut-off (Alpaca Basic: 15 minutes):
     `WAITING_PROVIDER_WINDOW`; nothing is requested for it and nothing is faked;
   * the provider's history for the window holds bars: `RESOLVED`, with `bars_found`, `bars_written`, provider
     and feed written on the row. A window the provider only partly has is `RESOLVED` with those counts, because
     M4.22 says buckets without ticks may be absent and M4 never invents them;
   * otherwise `UNRESOLVABLE`: the provider answered and holds nothing, or the window is older than the
     provider serves (history start). A missing part OLDER than the provider serves never becomes fetchable, so
     it does not wait.
5. **A failure that retrying can fix is raised**, so the queue's own retries and backoff apply; the outcome is
   also written on the gap. A rejected login or a missing entitlement ends the job as `BLOCKED` and is not
   retried. A resolved gap is never reopened by a late outcome.
6. **A scanner inside the live runtime only enqueues.** Every `market_data_gap_scan_seconds` (default 60) the
   owner of the live lease queues one job per due gap. Only the owner scans (it is the process that records the
   gaps; a standby does nothing until it takes over). The job key is `<gap id>:<last attempt, seconds>`: two
   scans before the worker runs queue one job; a gap attempted since (even by a job that crashed before writing
   its outcome) gets a fresh job when it is due again.
7. **Backoff, not a loop.** The wait before attempt n+1 is 5 minutes doubling to at most an hour. After 10
   attempts that reached the provider the scanner stops; the gap keeps its status (nothing is declared
   unresolvable without the provider saying so), the doctor says `ATTENTION`, and
   `market-data repair-gaps --gap <id> --execute` retries it by hand.
8. **Operator command:** `market-data repair-gaps [--gap ID] [--limit N] [--execute]`. Without `--execute` it
   lists what is due and contacts nothing. Doctor gains `live_gap_repair` (informational; `FAILED` only if the
   database cannot be read).

## Alternatives considered

* Resolving the live gap inside `run_backfill`: it would have to know about live feeds; the repair is the one
  place that does.
* Marking a gap `UNRESOLVABLE` after N failed attempts: that states a fact the provider never gave.
* A repair loop inside the runtime (no queue): a slow provider would stall the live loop and the work would be
  invisible to the job tooling.

## Consequences

* Gap repair reaches providers only through the shared budget, so it cannot starve user backfills or exceed the
  provider limit however many gaps a reconnect storm produces.
* A deployment with no worker process queues jobs that wait; `live-status` shows `gap_repair.enqueued`, and the
  doctor shows the unrepaired counts.
* Alpaca live and REST both use the feed `iex`, so there the backfill's own ingest can close the gap first; the
  repair then only writes its note on a gap that is already `RESOLVED`.
* Two repairs of one gap at the same time (the worker and the operator) are harmless: the claim (`REPAIRING`) is
  visible, not exclusive, and the store is content-addressed, so both write the same bars.
* Found while building it: the runtime status gained a `gap_repair` key, and the strict `/live-status` response
  model refused it; the route now declares it and a test serves the real runtime's own status through the route.
