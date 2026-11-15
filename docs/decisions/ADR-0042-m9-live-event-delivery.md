# ADR-0042 --- M9 live delivery of new events

Status: Accepted

Date: 2026-10-19

## Context

M9.27 asks that a new market event reach an open browser live, over the existing authenticated
application WebSocket, with this message, and without "one socket per source/instrument":

```json
{ "type": "market_event_created", "event_id": "...", "event_type": "...",
  "first_observed_at": "...", "instrument_ids": ["..."] }
```

Events are written by other processes (`news classify`, `news filings`, a worker), and a WebSocket
exists only inside the API process. M9.39's third latency leg, "persisted to WebSocket", and fourth,
"WebSocket to UI render", were listed as unmeasured because nothing was delivered.

## Source requirements

`spec/milestones/M09.md` M9.27, M9.39, M9.42 step 31; M1.14 (the one envelope every WebSocket message
must use, ADR for the system socket); M1.40 (shutdown order).

## Decision

1. **The message rides the system socket (`/api/v1/ws/system`) in the M1.14 envelope.** Following the
   drawing precedent (`drawing_changed` became `drawing.changed`), the type is `market_event.created`.
   The payload is the spec's four fields plus `persisted_at` (when the row was written, which is also the
   envelope's `occurred_at`); the field is not in the spec's example and is there because it is what
   the delivery latency is measured from. It carries no article text: the browser refetches.
2. **The API polls `market_events` by the time each row was written** (`created_at`, every
   `NEWS_LIVE_EVENT_POLL_SECONDS`, default 0.25 second, see the amendment below; 0 switches it off) and publishes each event once to
   every connected socket (`UserEventHub.publish_all`). A database notification was rejected: a missed
   notification is silent, a poll repairs itself.
3. **A late commit is still delivered, within a stated window.** A transaction stamps its rows when it
   starts and they become visible when it commits, so a row can appear with a `created_at` older than
   one already seen. Each poll looks back two minutes and skips what it already published (an in-memory
   set, forgotten after four minutes). **An event committed more than two minutes after its
   transaction began is not pushed.** That is a stated limit: a socket that reconnects and the pages
   (which poll every minute) refetch the truth from the REST API, and the replay stream (M9.28) is the
   record.
4. **Nothing is announced for what existed before the API started.** The first poll learns the existing
   events without publishing them.
5. **`instrument_ids` are the instruments the event concerns now:** those linked directly (not through a
   retracted link) and those a linked issuer issued on the day of the event. A link added after the
   event was created is not announced; the browser refetches on every message anyway.
6. **A failed poll is logged once per streak and tried again, never raised.** A database hiccup must not
   stop the API. Shutdown asks the publisher to stop and waits two seconds, cancelling only if it does not
   (M1.40).
7. **One socket per tab, however many things listen.** The web app's system socket is now shared
   (`api/shared-system-socket.ts`): the first listener opens it, the last one closes it, and a listener
   that joins late is handed the `system.hello` it missed. The drawings and the live events use the same
   connection. (The drawing hook's own comment had said a shared connection would be needed before a
   second consumer; this is that.)
8. **The page refetches, it does not patch.** On `market_event.created`, on `system.resync` (this socket
   fell behind its bounded queue) and on a `system.hello` after the first (the connection came back, so
   events may have been missed) the app refetches every list of events and the headlines. Nothing is
   shown from the message itself.
9. **The "persisted to WebSocket" leg is measured, inside the API.** `LiveStats` keeps the last 500
   delays between an event being written and being handed to the open sockets, counted only when at
   least one socket was open; `GET /api/v1/news/latency` returns them as `live_delivery` (empty when
   delivery is off), and the Sources tab says so ("a median of 0.7 s after being stored"). The doctor
   cannot see them (a socket exists only in the API) and says so. **"WebSocket to UI render" stays
   unmeasured**: it is the browser's own clock and nothing reports it, and the page says that too.
10. **`news doctor`'s `WebSocket` gate** moves from NOT BUILT to PASS on fixtures: the envelope, delivery to
    every open socket, no cross-user leak, and a socket that fell behind being told to resync. It says
    the poller and the socket are exercised by the integration tests, not by the command.

## Amendment (2026-10-19): the poll is 0.25 s, because 1 s missed M9.39's target

The 100-event burst test (ADR-0046) measured the persisted-to-socket leg against M9.39's initial local
target (p95 under 500 ms). With the 1 s poll the median was 0.47 s and **p95 0.98 s: over the target**;
a poll cannot deliver faster than half its interval on average and nearly its whole interval at p95. At
0.25 s: median 0.14 s, p95 0.24 s, maximum 0.26 s, all 100 delivered once and in order. The default is
now 0.25 s, and the load test fails if it is ever set above half the target. The window is re-read on
every poll, so the publisher now drops the events it has already published *before* looking up their
instruments (one query pair per new event instead of per poll): four polls a second cost no more
per event than one did. The poll is still a query on an indexed column; `0` still switches it off.

## Alternatives considered

* Postgres `LISTEN/NOTIFY` from each writer. Rejected: every writer must remember to notify, a missed
  one is silent, and the listener needs its own connection and reconnect logic.
* Push on a link change as well. Deferred: the spec's message is for creation; the page refetches on any
  message and polls every minute.
* A socket per page. Rejected by the spec and by the cost: it would double connections on a chart page.
* Reporting the render time from the browser. Deferred: it needs an authenticated write path for
  telemetry that nothing else needs yet.

## Consequences

Delivery is about half a poll interval plus a refetch away (0.7 s median measured live with the original
1 s default; 0.14 s with 0.25 s, see the amendment). A burst larger than the socket's bounded queue becomes a resync. The two-minute window is a
trade-off: widen it and a late commit is caught later, narrow it and fewer are caught.

## Security/risk impact

Owner-only (the socket is authenticated, origin-checked and re-validated at every heartbeat, M1.14), and
the message holds ids and a type, no text. A listener for another user would receive it too: there is one
user today and the broadcast is deliberate, since an event is not one user's.

## Migration/rollback

No schema change (`market_events.created_at` already existed). `NEWS_LIVE_EVENT_POLL_SECONDS=0`
switches the publisher off and the page falls back to polling.

## Revisit trigger

A writer that holds a transaction open longer than two minutes; more than one API process (the poller
would then run in each, which is correct for delivery but multiplies the polling); a link-change message;
or browser-side render telemetry.

## Verification sources

`spec/milestones/M09.md` M9.27, M9.39; `tests/integration/test_news_live_events_postgres.py` (14),
`tests/unit/news/test_live_stats.py` (8), `tests/integration/test_news_doctor_postgres.py` and
`test_news_latency_postgres.py`, `apps/web/src/api/shared-system-socket.test.ts` (6),
`use-live-events.test.tsx` (6), `features/news/components/news-feed.test.tsx`, and
`apps/web/e2e/live-events.spec.ts` (an event written by another process appears in the open Events tab
without a reload, against the real API and WebSocket).
