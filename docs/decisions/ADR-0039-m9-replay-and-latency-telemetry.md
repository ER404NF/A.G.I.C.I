# ADR-0039 --- M9 replay stream and latency telemetry

Status: Accepted

Date: 2026-10-19

## Context

M9.28 asks for a replay of events "exactly as they unfolded", so research and AI evaluation see an event
when this system saw it and not a moment sooner, with a correction or retraction keeping its own
availability time (M9.18). M9.39 asks for the latency of each leg from a publisher's publication to the
screen: publisher to first observed, first observed to persisted, persisted to WebSocket, WebSocket to
render. The WebSocket stream (M9.27) is not built, so two of those legs have nothing to measure.

## Source requirements

`spec/milestones/M09.md` M9.14, M9.18, M9.28, M9.39, M9.45 (replay and latency gates);
ADR-0029 and ADR-0035 (first-observed time; what a past view may contain).

## Decision

### Replay

1. **One stream, four kinds of entry, each stamped with when it became known:** `EVENT_KNOWN`,
   `EVENT_UPDATED` (the item behind an event was edited by the publisher, or a person recorded a
   correction or retraction), `LINK_ADDED` and `LINK_RETRACTED`.
2. **A link an exact rule made from what the event carried is part of `EVENT_KNOWN`,** not a separate
   entry: it is as old as the event (ADR-0035). A person's or a matcher's link is `LINK_ADDED`, stamped
   when the row was added.
3. **`EVENT_KNOWN` shows the event as it was then:** the headline and the status come from the latest
   version of the item that existed at that moment, not the current one.
4. **The order is total and stable:** by time, then by kind (known, updated, link added, link
   retracted), then by id. Nothing is ordered by arrival at the database or by happened-time.
5. **Folding a prefix of the stream up to T gives exactly what `GET /events?as_of=T` shows.** A test
   holds the two to each other, so the stream and the point-in-time reads cannot drift apart.
6. **`GET /api/v1/replay`** is owner-only, takes `from` and `to` (both ends inclusive), `limit` (1 to
   500, default 100) and an opaque keyset `cursor` over (time, kind rank, id). Paging by cursor returns
   exactly what one large page returns, including several entries at the same instant. The response
   states that times are when this system first knew and that bulk-imported items are knowable only from
   the import.
7. **`news doctor` has a replay gate:** it walks the stream (up to 5000 entries) and fails when the
   order is not strict or an update or a link change precedes the event or link it belongs to.

### Latency

8. **Two legs are measured, two are listed as unmeasured.** Publisher to first observed, and first
   observed to persisted. "Persisted to WebSocket" and "WebSocket to UI render" are returned by name in
   `unmeasured`; they are never reported as zero.
9. **Publisher to first observed is the feed's delay plus our polling interval.** M9.39 says this is
   outside the application's control. It is shown so a reader knows how late "real time" is, and the UI
   says so in those words. Only a publisher time with a known zone counts (an explicit offset or the
   source's declared zone).
10. **A publisher time later than the moment we first saw the item is counted apart,** as
    `publisher_clock_ahead`, and never averaged in as a negative latency.
11. **First observed to persisted uses `ingested_at`.** Items made by the filing bridge are first seen
    when M8 first saw the filing, not when the bridge ran, so derived sources have no such leg and are
    left out of it (they are still listed with their item count).
12. **Percentiles are p50, p90, p95 and the maximum,** by linear interpolation between ranked values,
    over items first seen in a window (`hours`, 1 to 2160, default 168). The initial local target is p95
    under 2 seconds for the second leg; it is an inference in the spec, not a requirement, and is
    returned beside the numbers.
13. **The doctor reports latency as a WARN while two legs are unmeasured,** even when the measured legs
    are within target, and says whether the second leg is within or over its target. It never passes a
    gate whose full meaning cannot yet be checked.
14. **`GET /api/v1/news/latency`** is owner-only; the Sources tab shows one line per source in plain
    units ("a median of 42 s after the publisher's time, 95% within 3.1 min").
15. **A feed's first successful read is history, not delay (amended the same day).** The first
    successful poll of a feed returns what the publisher had already published, sometimes weeks before
    this app existed. A live run over the real Fed and ECB feeds reported a median of 63 days. Items
    first seen in a feed's first successful read (an `OK` run; failed and not-modified runs do not
    count, and a feed is its own source and URL) are counted as `backlog_items` and left out of the
    publisher-to-first-seen leg and the publisher-clock-ahead count. They stay in the
    observe-to-persist leg, which measures only our own write. An item first seen exactly when that
    read finished is still part of it. The Sources tab says how many were left out and, when nothing
    else has been seen, says there is no delay to measure yet.
16. **The persisted-to-WebSocket leg is now measured (ADR-0042).** Inside the running API, from the moment
    a new event was written to the moment it was handed to the open sockets; `GET /news/latency` returns it
    as `live_delivery`, and `unmeasured` then lists only the render leg. The doctor cannot see it, because
    a socket exists only in the API, and says so.

## Alternatives considered

* A replay ordered by `event_time`. Rejected: it is look-ahead.
* Reporting the unmeasured legs as 0 or as "n/a" inside the numbers. Rejected: a missing measurement must
  read as missing.
* Treating a future publisher time as zero latency. Rejected: it hides a publisher clock that is wrong.
* Measuring persisted-to-WebSocket from a log. Deferred until the stream exists.

## Consequences

The stream's cursor is a keyset over three fields, so a consumer must treat it as opaque. A bulk import
is one burst of `EVENT_KNOWN` entries at the import time. The latency numbers depend on publishers'
stamps being honest; a feed with no zone gives no publish-to-seen measurement at all, and the UI says so.

## Security/risk impact

Owner-only, read-only. Nothing from a request is part of SQL text (the latency statements are plain
literals that bind values). The replay is the consumer interface the AI evidence contract (M9.29 to
M9.31) will read, so its no-look-ahead property is what keeps an AI evaluation honest.

## Migration/rollback

No schema change.

## Revisit trigger

The WebSocket stream (M9.27) exists, so the two unmeasured legs can be measured; or an instrument or
source whose replay exceeds the doctor's 5000-entry walk; or a decision to give bulk-imported history an
earlier availability.

## Verification sources

`spec/milestones/M09.md` M9.28, M9.39; `tests/integration/test_news_replay_postgres.py` (8),
`tests/unit/news/test_replay_order.py` (2), `tests/integration/test_news_latency_postgres.py` (9),
the doctor tests, `features/news/components/news-feed.test.tsx` and `lib/format-time.test.ts` on the web
side, and `apps/web/e2e/events.spec.ts` (replay paging and the latency report over real HTTP).
