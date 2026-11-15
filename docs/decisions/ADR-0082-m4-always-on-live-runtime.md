# ADR-0082 --- M4: the live market-data runtime hosted beside the API, driven by demand

Status: Accepted (foundation closeout pass 2, 2026-11-05; M4.66, M4.67, M4.68, M4.142)

Date: 2026-11-05

## Context

Everything a live stream needs existed and was tested piece by piece: the PostgreSQL single-owner lease
(`lease.py`), the connection manager with backoff and gap recording (`live_manager.py`), the sink that fans
events out to the browser bus, the bar builder, the latest-state and gap writers (`live_sink.py`), the flush
loop (`live_service.py`) and the browser bus with refcounted subscriptions (`bus.py`). Nothing built them from
configuration, connected the bus's demand to the symbol budget, or ran them in a process. The API's bus used
a resolver that refused everything, so no browser could ever receive a live event.

M4.67 gives the topology: the API process hosts the live manager, the worker does REST backfill, gap repair
and refreshes, **only one process owns the provider streams** (a PostgreSQL advisory lease named
`market_data_live_manager`), and if the lease is unavailable the HTTP API still runs without a duplicate
stream.

## Source requirements

`spec/milestones/M04.md` M4.66 (internal live bus), M4.67 (process topology and lease), M4.68
(backpressure), M4.16-M4.17 (SAVED is not STREAMED: the symbol budget), M4.74 (connection states).

## Decision

1. **`LiveMarketRuntime` (`marketdata/live_runtime.py`) is started by the API lifespan** when
   `MARKET_DATA_LIVE_ENABLED` is true (the default; tests turn it off in the settings fixture). It holds ONE
   lease for all providers; each provider's `LiveMarketService` borrows a view of it. A process that cannot
   take the lease does not stream and retries every few seconds, so a second API process takes over when the
   owner dies; a lease that is lost while streaming stops every stream at once and the runtime takes it back.
2. **Demand drives connections.** The bus tells the runtime when the first subscriber of an (instrument,
   channel) arrives and when the last one leaves (`SubscriptionListener`, attached with `set_listener`, which
   also announces demand that already exists). The runtime turns that into the wanted symbols of each
   provider's `SubscriptionBudget`; the budget decides what fits and the rest is reported as
   `snapshot_only`. A provider with no demand holds no connection; `idle_close_seconds` after the last
   subscriber it is closed, and the next subscriber opens a new session (a `LiveManager` cannot be restarted
   once stopped, so each session is a new manager and sink).
3. **Which provider is chosen is not decided here.** The bus's resolver (policy, instrument type, whether
   keys exist) already decides, per request on the server; the runtime only follows the source the resolver
   gave. A subscription routed to a provider this process does not run is counted
   (`unrouted_subscriptions`) and listed under `unconfigured` with the reason, never dropped silently.
4. **Failure handling is explicit, not blind.** The manager reconnects with backoff. A session that ends
   anyway is restarted after `restart_delay_seconds`. A rejected login or a missing entitlement
   (`AUTH_FAILED`, `DISABLED`) HALTS that stream: retrying cannot help until the configuration changes, and
   hammering a provider with bad keys is how accounts get blocked. The halted state, the last error and the
   reconnect, quarantine, flush-failure and dropped-bar counters are in `GET /api/v1/market-data/live-status`
   (owner only).
5. **No new browser message is invented.** The spec's browser protocol (M4.69-M4.72) has no status frame; a
   browser learns that a feed degraded the way M4.72-M4.74 say: its own heartbeat, the freshness label from the
   latest-state API, and the status endpoint above.
6. **Ceilings.** The application ceiling is `MARKET_DATA_LIVE_MAX_SYMBOLS` (default 28, M4.16). Alpaca's
   provider ceiling is the documented 30; Coinbase's equals the application ceiling because no per-socket
   limit has been verified and none is invented.
7. **Shutdown is graceful.** On stop each session's manager ends, the service writes the last buffered state
   (retried), and the lease is released. The API waits `LIVE_STOP_GRACE_SECONDS` before cancelling.

## Alternatives considered

* A separate always-on process: M4.67 puts the manager in the API process; a second process would need its
  own deployment story for no gain at this scale. The lease makes a separate process possible later without a
  code change (set the flag off in the API, run the runtime elsewhere).
* One connection per provider held open permanently: Alpaca Basic allows one connection and a held socket
  with no subscribers wastes it and hides real problems; demand-driven connections cost a reconnect on the
  first chart open.
* Retrying a rejected login with backoff: rejected.

## Consequences

* Alpaca's stream has only ever run against a local server that speaks the documented protocol; the first
  real session needs the owner's keys (OWNER-ACTIONS 2).
* Live Alpaca bars are labelled with an UNKNOWN session until a calendar-aware classifier is wired into the
  sink; the sink's default is the truthful one.
* Browser-side live wiring of the chart is a separate step (CLOSEOUT 05-B7).
