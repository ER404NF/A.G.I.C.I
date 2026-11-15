# ADR-0044 --- M9 event-to-price outcomes

Status: Accepted

Date: 2026-10-19

## Context

M9.24 says: "Using M4 market data, derive: return +1m, +5m, +15m, +1h, +1d, maximum favorable excursion,
maximum adverse excursion, volume response, volatility response. Anchor at `available_to_system_at`.
Derived outcomes are separate from source evidence." It defines none of the nine beyond their names. The
research use is an event study: what did price do after an event, measured so that it cannot flatter the
event or leak the future into a decision.

## Source requirements

`spec/milestones/M09.md` M9.14, M9.24, M9.29 (evidence is separate); M4 (stored bars and their lineage).

## Decision

The definitions are this ADR's, not the spec's; they are stated in `news/event_outcomes.py`, returned in
every response, and shown in the page under "How this is measured".

1. **Anchor.** The moment this system first knew of the event (`first_public_observed_at`).
2. **Entry** is the open of the first bar that starts at or after the anchor: the first price this system
   could have traded at. A bar already open at the anchor is never used (its open predates the event). The
   delay between the anchor and the entry is reported, never hidden: news that arrives over a closed market
   is entered at the next open and says how late that was (three days over a weekend).
3. **Return +h** is the close of the last bar that has ended by entry + h, over the entry price, minus one.
   Bars are never filled forward: if the nearest ended bar is more than one bar away the horizon is not
   measured (`GAP_AT_HORIZON`: a gap in the data, or the horizon has not happened yet; the bars cannot tell
   the two apart). A horizon shorter than the bars is not measured either
   (`BARS_LONGER_THAN_HORIZON`: daily bars cannot say what happened in a minute).
4. **Excursions** are for a LONG position over the 24 hours after entry (a short's are the mirror): the
   highest high and the lowest low of the bars inside that window against the entry price, with how many
   bars and how much of the window they cover, and whether that is complete (within one bar of the end).
5. **Volume response** is the volume in the hour after entry over the median volume of the up to 24 hours
   before entry that have bars. **Volatility response** is the standard deviation of bar-to-bar log returns
   in the hour after entry (at least ten returns) over the median of the same measure for those earlier
   hours. An hour with no bars is not counted as a quiet hour. Fewer than three earlier hours is
   `NO_BASELINE`; earlier hours with no volume or no movement are `ZERO_BASELINE`. The baseline is the hours
   before the ENTRY, so a weekend gives no baseline rather than last Friday's. There is no seasonal
   adjustment: an event at the open is compared with the quiet hours before it, which flatters its response.
6. **A missing number says why and is never zero.** Every reading is a value or a reason from a closed list.
7. **Pure and reproducible.** `compute_outcomes(anchor, bars, timeframe)` reads no database, clock or event;
   the same bars give the same answer. Bars before the entry can only move the baselines, never a return or an
   excursion.
8. **Derived, separate and not a forecast.** The outcomes are in their own route
   (`GET /api/v1/events/{event_id}/price-outcomes?instrument_id=&timeframe_seconds=&session_policy=`,
   owner-only) and never enter the evidence document (ADR-0043). They use bars after the event, so they are
   research about the past and are not available to a decision made when the event became known; the
   response says so. The route asks for the bars from 24 hours before the anchor to eight days after it
   (a long weekend's delay plus the day measured), one timeframe from one source lineage as the market-data
   service resolves it, and reports the source, the number of bars and whether they were cut short.
9. **The response says whether the event is tied to the instrument** (directly, or through its issuer, as of
   now): measuring an event against an instrument it is not about is allowed (a market index, say) and is
   labelled.
10. **The page shows it on demand.** An event card shown for one instrument (the instrument's panel, the
    chart's list) has "How price responded", loaded when first opened: bars of 1, 5, 15 minutes, 1 hour or
    1 day (hourly by default, the finest an instrument usually has stored), the entry and its delay, each span
    as a signed percentage or why it is missing, the excursions (partial when the bars do not cover the 24
    hours), the volume and movement multiples, and the definitions.

## Alternatives considered

* Entry at the close of the bar containing the anchor. Rejected: it uses a price from before the event was
  known (or a price from after, depending on where in the bar it landed).
* Fill missing bars forward. Rejected: it invents a price.
* A seasonal baseline (the same hour on earlier days). Not built: it needs days of bars and a calendar, and
  the plain baseline's bias is stated.
* Storing outcomes. Not built: they derive from bars that can be revised, so they are computed when asked.
* Excursions for each horizon. Deferred: one 24-hour window is what M9.24 names.

## Consequences

An instrument with only daily bars answers +1d, the excursions over the next bar and nothing finer, and says
so. Hourly or 15-minute bars cannot give a volatility response (too few returns an hour), and say so.
Revised bars change the outcomes on the next request. A recent event's later horizons are "not measured"
until their bars exist.

## Security/risk impact

Read-only, owner-only. No credential or provider choice from the browser: the market-data service resolves
the source. The outcomes never reach the AI evidence document, so an AI is not handed future prices as if
they were known at the event.

## Migration/rollback

No schema change.

## Revisit trigger

A seasonal baseline; outcomes stored for a study; an AI research mode that wants them as labels (they must
stay separate from its inputs); or a decision to measure around an event's own time as well as when it was
known.

## Verification sources

`spec/milestones/M09.md` M9.24; `tests/unit/news/test_event_outcomes.py` (27),
`tests/integration/test_news_outcomes_postgres.py` (8), `features/events/components/price-response.test.tsx`
(12), `lib/format-percent.test.ts`, and `apps/web/e2e/events.spec.ts` (the route over real HTTP on BTC-USD's
stored bars and the section opened in the real chart page). Live: a seeded BTC-USD event measured at 15
minutes, 1 hour and 1 day.
