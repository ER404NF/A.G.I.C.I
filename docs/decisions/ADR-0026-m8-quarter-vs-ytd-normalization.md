# ADR-0026 --- M8 quarter-only versus year-to-date normalization

Status: Accepted

Date: 2026-10-18

## Context

A 10-Q reports a three-month and a year-to-date duration for the same flow; a 10-K reports a year.
Labelling a duration "Q2 revenue" because it appears in a Q2 filing would put six months of revenue
in a quarter column.

## Source requirements

`spec/milestones/M08.md` M8.20-M8.22 (period types, fiscal periods, quarterly vs year-to-date),
M8.38 (TTM), M8.58 (quality flags).

## Decision

1. **A duration is classified from its own start and end**, in inclusive days: quarter-only 84-98,
   six-month year-to-date 168-196, nine-month 252-294, annual 350-378 (these cover calendar
   quarters, halves, nine months and years as well as 13/26/39/52/53-week fiscal calendars). Anything
   else is `UNCLASSIFIED` with an `UNUSUAL_DURATION` flag, never rounded to the nearest kind.
2. **The filing's `fp` label is only a cross-check.** It records which filing the fact appeared in,
   not what the fact measures; a disagreement is flagged, not obeyed.
3. **A quarter is derived only by subtracting two FILED facts that start on the same fiscal-year
   start:** Q2 = six-month - Q1, Q3 = nine-month - six-month, Q4 = annual - nine-month. The result is
   `value_origin = DERIVED`, carries the formula and the ids of both operands, is knowable only when
   both were, and never replaces a filed quarter. A year-to-date fact with no base is reported as a
   `MISSING_PRIOR_PERIOD` gap, not guessed.
4. **Only additive flows are derived:** currency-denominated flow metrics. Per-share values and share
   counts are never derived or summed (weighted counts change between periods).
5. **Filed beats derived at read time.** Once the filing that reports a quarter is knowable, the
   filed value is served and the earlier derivation is not (`period=quarterly` and TTM alike); before
   it, the derivation is what could be known and is labelled as derived.
6. **TTM is four contiguous quarter-only values** of one currency and scope spanning about a year
   (ADR-0020); a derived quarter may be an input and is flagged `INCLUDES_DERIVED_QUARTER`.
7. **The filed year-to-date facts are never touched.** They stay in the store and appear in the API
   when no period filter is given.

## Alternatives considered

* Trust the filing's fiscal-period label to decide quarter versus year-to-date. Rejected: comparative
  columns and 52/53-week years make the label wrong too often.
* Derive per-share quarters by subtraction. Rejected: it produces numbers nobody reported and that
  are not additive.

## Consequences

Some quarters exist only as derivations, visibly. A company with an irregular fiscal calendar yields
`UNCLASSIFIED` facts and unavailable TTM windows rather than a wrong number.

## Security/risk impact

None beyond data quality.

## Migration/rollback

No data is migrated; classification and derivation are recomputed by the normalizer.

## Revisit trigger

A source that labels periods explicitly (Inline XBRL contexts), or a metric that needs a different
derivation (cash-flow items reported only year-to-date by some filers).

## Verification sources

`spec/milestones/M08.md` M8.20-M8.22, M8.38, M8.58;
`apps/api/tests/unit/fundamentals/test_normalization_core.py` (classification, derivation),
`apps/api/tests/integration/test_fundamentals_api_postgres.py`
(`test_a_quarter_and_the_year_to_date_ending_the_same_day_stay_apart`,
`test_a_filed_quarter_replaces_an_earlier_derivation_once_it_is_knowable`).
