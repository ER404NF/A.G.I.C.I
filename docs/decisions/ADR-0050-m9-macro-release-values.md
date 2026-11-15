# ADR-0050 --- M9 Macro release values: actual, previous, revised previous, consensus and surprise

Status: Accepted

Date: 2026-10-19

## Context

M9.23 says an official source may provide an actual, a previous, a revised previous, the period, the
unit and seasonal-adjustment metadata; that consensus is a separate data source; that a surprise
(`actual - consensus`) is said only when the consensus is valid; that a standardized surprise is
optional; and that AI must never invent consensus. The calendar (ADR-0041) says when a release is
expected; nothing yet held what it said. Fetching the numbers from BLS and the other statistics offices
is parked (BLS refuses the generic user agent, and the contact-email decision is the owner's), so what is
built here is the store, the arithmetic, the commands and the API, fed by a person.

## Source requirements

`spec/milestones/M09.md` M9.23, M9.14 (point in time), M9.22 (the calendar keeps its history), M9.44
(AI evidence rules); `spec/SECURITY.md` (the AI has no authority to write what it cannot read).

## Decision

1. **One append-only table, `macro_release_values`.** A row is one number: a series (`us.cpi.yoy`), a
   release (its period), a kind (`ACTUAL`, `PREVIOUS`, `REVISED_PREVIOUS`, `CONSENSUS`), the period the
   number is about (a year, a quarter, a month or a day, parsed to its first and last day), an exact
   decimal of at most ten places (the column's; more is refused, not rounded), its unit (a closed list),
   its seasonal adjustment (`SA`, `NSA`, `NOT_APPLICABLE`, `UNKNOWN`), when the source published it
   (`release_time`), and when this system recorded it (`observed_at`). A row is unique by series, kind,
   release, period, source and the moment it was recorded. Nothing is edited. A
   revised number is a new row, and a view as of a moment sees the newest row recorded by then
   (ADR-0025/0033). `observed_at` is "now" at the command and is never given by the caller, so a number
   cannot be backdated.
2. **Previous and revised previous are about the period before the release** and name the release that
   stated them (`release_period`), which must come after their own period. An actual and a consensus are
   for the period of their own release.
3. **A consensus is a different thing from a different source.** It has the kind `CONSENSUS`, a source
   kind `CONSENSUS_PROVIDER` and a named provider, and `release_time` is when the forecast was taken (not
   in the future). It is written by a person. **A model never writes one:** the code refuses it and the
   database refuses it (`ck_macro_release_values_consensus_is_a_persons`); an AI may record an official
   number it read off a release, but only with where it is published.
4. **An official value says where it is published** (an https link, or the news item of the release); a
   consensus says who the provider is and what the basis was. Every row has a source name and a basis. A
   link may only be https. The database repeats each of these rules, and also that an actual and a
   consensus are about their own release's period (`ck_macro_release_values_own_release_period`).
5. **The surprise is `actual - consensus`, and only when it can be said.** The consensus must be for the
   same period, in the same unit and the same seasonal adjustment (an unknown adjustment is not the same
   as anything), taken at or before the release, and **recorded here at or before the release**: a
   forecast written down after the number is out is not a forecast. Where a consensus was on record before
   the release the one then in force is used; otherwise the later one is shown for reference and gives
   no surprise. When no surprise can be said, the reason is one of a closed list (`NO_CONSENSUS`,
   `UNIT_MISMATCH`, `ADJUSTMENT_MISMATCH`, `ADJUSTMENT_UNKNOWN`, `CONSENSUS_AFTER_RELEASE`, ...) and the
   number is absent: **never a zero.**
6. **The standardized surprise** is the surprise over the sample standard deviation (n - 1) of the
   series' **earlier** surprises in the same unit and adjustment, never including itself, and only from
   `MIN_HISTORY` = 8 earlier ones; fewer gives `TOO_LITTLE_HISTORY`, and a series whose surprises never
   varied gives `ZERO_DISPERSION`. It is a number to four places.
7. **Re-recording the same number is refused** (same series, kind, period, source, value, unit,
   adjustment and release time); a changed one is accepted and the audit event says `revision: true`.
   The same number from a different source is its own record.
8. **Every recording is audited** in the same transaction (`news.macro_value_recorded`: series, kind,
   period, value, unit, source, origin, whether it revised an earlier one).
9. **Surfaces:** the commands `news macro add|list|series`; `GET /api/v1/macro-series` and
   `GET /api/v1/macro-releases?series_key=&as_of=&limit=` (owner only; decimals sent as text; the reason
   beside every missing number; `as_of` a point-in-time view that needs a time zone; an unknown series is
   a 404 and a known one with nothing yet is an empty list); and a doctor check, `macro release values`,
   that runs the rules on fixtures through the real code, then fails if any consensus is not a person's,
   any value was recorded before it was published, or any official value says nowhere where it is
   published, and warns about a series that mixes units, a value without an audit event, and an empty
   store.
10. **The page:** a Macro tab on the News page, read only. A series picker, then each release newest
    first: the actual, previous, revised previous and consensus (a missing one says "not recorded"), the
    surprise with its sign (an exact hit is a plain 0) or the reason there is none in words, how many of
    the eight earlier surprises a z had, and where each number came from and when it was written down.
    Units and adjustments are written in words; a link is shown only if it is plain https.
11. **Not built:** fetching from the statistics offices (parked with the SEC/BLS decision); an import of
    a provider's file; including the values in the point-in-time export (ADR-0047); using a surprise in
    event outcomes (ADR-0042) or as a feature.

## Alternatives considered

* Putting the actual and the consensus in one row. Rejected: they are from different sources with
  different authority, and M9.23 says consensus is separate.
* A model-assisted consensus ("estimate what economists expected"). Rejected by M9.23 and the AI
  boundary: a number with no provider is invented.
* Letting the caller give the recorded-at time, to load history. Rejected: it makes backdating possible.
  A historical series is loaded as it is recorded, with the real release time, and its surprises then
  respect the rule that the consensus was on record before the release only for numbers recorded in time.
* Storing floats. Rejected: values are exact decimals; the standard deviation is computed in floating
  point only for the divisor and the result is rounded to four places.
* Letting the column round a value with many places. Rejected: the number a person typed would not be
  the number stored and audited.
* Using the population deviation. Rejected: the earlier surprises are a sample.

## Consequences

Nothing appears until a person records it. A history loaded after the fact has consensus values written
after their releases, and by rule 5 gives no surprises (the data says so rather than pretending). This is
the cost of never backdating; a provider import would need to carry the time the forecast was really
published by the provider, and that has to be a decision of its own.

## Security/risk impact

Owner-only and read-only on the API; writing is a command, audited, with every refusal leaving nothing
behind. The rule that a model cannot write a consensus is held in the code, the schema and the doctor.
No outbound request is made.

## Migration/rollback

`a1c3e5f70022_macro_release_values` (a new table with its thirteen checks, one unique key and one index);
downgrade drops it. Verified up, down and up on the development and e2e databases, and `alembic check`
is clean. The route's models are named `Macro...Out` and the reason enum `MacroReason`, so none of them
takes a qualified name in the contract the way `SourceOut` and `EventOut` (defined in several modules) do.

## Revisit trigger

A source of consensus the owner subscribes to (then its terms of use, its publication times and an
import); fetching the official numbers; a chart of a series or of its surprises; macro surprises used by
event outcomes or the AI research mode; a series that changes unit.

## Verification sources

`spec/milestones/M09.md` M9.23; `tests/unit/news/test_macro.py` (51: periods, the surprise gates, the
standardized surprise and its history, out-of-order releases); `tests/integration/test_news_macro_postgres.py`
(88: recording and the audit, every refusal writing nothing, the database refusing the same rows, the limits
accepted exactly, the same number again, a view as of a moment across a revision, a consensus written after
the release, a ten-release series, the API, and the doctor gate on healthy and damaged data);
`tests/integration/test_news_macro_surfaces_postgres.py` (20: every option of the commands, their defaults, the
list's limit and moment, and each rule the gate runs on fixtures); `features/news/components/macro-releases.test.tsx`
(34) and `e2e/macro.spec.ts` (4) for the tab.
