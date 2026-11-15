# ADR-0041 --- M9 scheduled-events calendar

Status: Accepted

Date: 2026-10-19

## Context

M9.22 asks for a "separate point-in-time calendar" of things that have not happened yet (FOMC, CPI, the
employment report, known earnings, KAP's expected reporting window): `scheduled_event` and
`scheduled_event_revision`, with the rule that "schedule revisions must be historical" so that a backtest
cannot use "today's corrected calendar as if it was known earlier". M9.33 names the tables
(`scheduled_events`, `scheduled_event_revisions`), M9.36 the route (`GET /api/v1/scheduled-events`) and
M9.35 a `scheduled-events.tsx` component. The spec gives no columns, no states and no source for the
calendar. What follows fills those in; each choice below is a decision here, not a requirement quoted from
the spec.

## Source requirements

`spec/milestones/M09.md` M9.14, M9.22, M9.33, M9.35, M9.36, M9.42 step 28; ADR-0029, ADR-0033, ADR-0037.

## Decision

1. **An entry is an identity; everything else is a revision.** `scheduled_events` holds a permanent
   `calendar_key` (a name a person gives it: lower-case letters, digits, `.`, `_`, `-`), a title, the event
   type it is expected to become (the M9.20 taxonomy, optional) and the issuer it is about (optional).
   `scheduled_event_revisions` holds when it is scheduled for, how firm that is and where that comes from.
2. **Revisions are appended and never edited.** Revision numbers run 1, 2, 3 without gaps. A revision that
   changes neither the time nor the status is refused (a note-only edit is not a revision).
3. **A revision is stamped with the moment it was recorded, and that is always "now".** `observed_at`
   cannot be backdated: recording a schedule in November that the publisher announced in July makes it
   known here from November, with the publisher's own date kept apart as `source_published_at` (a claim).
   A revision cannot be recorded earlier than the one before it.
4. **A view as of T shows the latest revision recorded by T.** An entry first recorded after T is not
   there; an entry later moved or cancelled is shown as it was then; `history` lists only the revisions
   recorded by T. This is the whole of "backtests cannot use today's corrected calendar".
5. **Time is an exact moment or a window, never a window narrowed to its start.** `time_precision` is
   `EXACT` (no end) or `WINDOW` (an end after the start): a release known only by its day, or KAP's
   expected reporting window, is a window. All times carry a zone and are shown in UTC.
6. **Status says how firm it is:** `EXPECTED` (a window, an estimate), `CONFIRMED` (the publisher fixed it)
   or `CANCELLED`. A new entry cannot start cancelled; a cancelled entry can be reinstated by a later
   revision. Cancelled entries are hidden unless asked for (`include_cancelled`), and a view from before
   the cancellation still shows the entry.
7. **A person records the calendar, with where it comes from, and every recording is audited.** `basis`
   (required, up to 1000 characters) and an optional https `source_url`; `news.schedule_recorded` in the
   same transaction. Nothing is fetched: the spec names no calendar source or adapter for these, and
   scraping a publisher's HTML calendar is not specified, so none is invented. (The Fed's, ECB's and
   BLS's calendars could become adapters later; BLS stays blocked, see the BLS note in the evidence.)
8. **`GET /api/v1/scheduled-events`** (owner-only) takes `from` and `to` (keeps the entries whose time
   overlaps that range), `as_of`, `event_type`, `include_cancelled`, `limit` (1 to 200, default 100) and an
   opaque keyset `cursor` over (start, id), soonest first. Each entry carries its `current` revision, the
   `history` recorded by `as_of` and `first_recorded_at`. No detail route: the history is in the list.
9. **The commands:** `news schedule add`, `revise`, `cancel` and `list` (with `--as-of` and `--all`). A
   revision names only what changed; the rest is taken from the current revision.
10. **The News page has a Scheduled tab** (upcoming, or the last 30 days and upcoming; cancelled on
    request) showing the type, how firm, the time or the window, where a date moved from, the source and
    when it was first recorded, with every revision under "History". It says a date is what a source
    said when it was recorded, not a promise.
11. **`news doctor` has a `scheduled events` gate:** FAIL when revisions are not numbered 1, 2, 3 or an
    entry has none, when one was recorded earlier than the one before it, or when one changed nothing;
    WARN when a revision has no audit event, and when the calendar is empty (it says how to fill it). The
    `REST API` gate now lists `/scheduled-events` as served.

## Alternatives considered

* A `known_at` the person supplies. Rejected: it would let an operator rewrite what was known when, which
  is exactly the look-ahead the calendar exists to prevent. A historical calendar can be recorded, but it
  is known from the day it was recorded (the same rule as bulk imports, ADR-0029).
* Link a scheduled entry to the event it becomes. Deferred: it needs a way to say "this event is that
  entry" that a person can audit, and nothing consumes it yet.
* Fetch the calendars of the Fed, ECB and BLS. Not built: no adapter is specified, BLS refuses the generic
  user agent, and a scraped HTML page is a parser to maintain.
* A separate `DAY` precision. Rejected: a date-only entry is a window over that day.

## Consequences

The calendar starts empty and is only as complete as a person makes it. A schedule recorded late is known
late. Moving an entry changes nothing already recorded: the old time stays in `history`. Macro values
(M9.23: actual, previous, consensus, surprise) are not built and are not part of this table.

## Security/risk impact

Owner-only, read-only API. Text from a person is shown escaped; a source address is refused unless https
and is linked only when it is a plain https address. Nothing the AI produces writes to the calendar.

## Migration/rollback

`a1c3e5f70020` adds the two tables. Downgrade drops them (and the calendar with them).

## Revisit trigger

A calendar adapter (Fed, ECB, KAP), a decision to link entries to the events they become, macro release
values (M9.23), or a scheduler that polls around the dates on this calendar (M9.8, "P0 official scheduled
releases").

## Verification sources

`spec/milestones/M09.md` M9.22; `tests/integration/test_news_scheduled_postgres.py` (19), the audit
catalog test, `features/news/components/scheduled-events.test.tsx` (10), and
`apps/web/e2e/scheduled.spec.ts` (the tab in the browser against the real API, axe in both themes, and a
point-in-time read over real HTTP).
