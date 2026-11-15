# ADR-0038 --- M9 event markers on the price chart

Status: Accepted

Date: 2026-10-19

## Context

M9.25 puts an M5 marker on the chart at an event's availability time, with several events in one bar
shown as a stack with a count, and a popup carrying the headline, source, type, publication and first
observation times, linked instruments, correction status and a source link. The chart is a canvas
(Lightweight Charts); a marker on it cannot be reached by keyboard or read by a screen reader.

## Source requirements

`spec/milestones/M09.md` M9.14, M9.25, M9.41 ("chart marker stacking"); the accessibility rules of M2.

## Decision

1. **A marker sits at when this app first knew, never at when the event happened.** The placement
   function takes the event's `first_public_observed_at`. A headline therefore never appears on a bar
   that closed before anyone here could have read it.
2. **The marker sits on the bar open at that moment; in a gap, on the next bar.** A bar is open from its
   start up to, not including, its end. An event known on a weekend or during a halt is marked on the
   first bar a decision could have used it on. An event before the first loaded bar, or after the
   newest one, has no bar to sit on and gets no marker.
3. **Several events in one bar are one marker with a count,** listed oldest first by when they became
   known; ties are broken by id so the order is stable.
4. **Placement is recomputed from the bars the chart holds,** on every data change, so a marker follows
   history merged in, a bar that opens, and a revised bar. The chart library is touched in one place
   (the controller); the placement is a pure function with no library or canvas.
5. **The list is the popup.** Instead of a floating popup that only a pointer can open, every event is
   listed under the chart ("Events on this chart (N)", closed by default, absent when there are none)
   with the facts M9.25 names. The list reuses the event card: type, source, headline linked to the
   source (only a plain https address becomes a link), when it happened and when this app first knew,
   how it was believed, the companies it is tied to and how, and whether the item behind it was later
   updated, corrected or retracted.
6. **The correction status is point in time.** `source_status` on an event is the primary item's status
   as of the view, so a retraction shows only from when it was recorded.
7. **One request, the newest 100 events.** The chart asks for an instrument's newest events in one
   request; older events are neither marked nor listed. A failed request means no markers and does not
   touch the chart.

## Alternatives considered

* Mark at the event's own time. Rejected: it is look-ahead drawn onto a chart.
* A floating popup on click. Not rejected for good: it can be added on top of the list, but the list is
  what keyboard and screen-reader users have, so it comes first.
* Page through all events. Deferred: no instrument has near 100 yet.

## Consequences

An event whose availability falls outside the loaded bars is in the list but not marked; scrolling
further back loads bars but not older events beyond the newest 100. Markers are one colour for every
type; colour by type waits for a decision on what colour carries.

## Security/risk impact

None beyond the events API's own: text is shown escaped, links only when https.

## Migration/rollback

No schema change; `source_status` is a new field on the events API.

## Revisit trigger

An instrument with more than 100 events; a request for a clickable popup; or per-type marker styling.

## Verification sources

`spec/milestones/M09.md` M9.25; `apps/web/src/features/chart/chart-engine/chart-event-markers.test.ts`
(8), the controller and chart tests, `apps/web/e2e/events.spec.ts`; a screenshot of the real chart with
the seeded events (a stack marked "2" and a lone dot).
