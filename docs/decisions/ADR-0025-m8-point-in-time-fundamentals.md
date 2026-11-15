# ADR-0025 --- M8 point-in-time fundamentals

Status: Accepted

Date: 2026-10-18

## Context

A backtest at time T may use a fact only if its filing was public at or before T. A restatement filed
next year must not change what was known this year, and nothing in an answer may hint that a later
filing exists. This is the hard acceptance test before M12.

## Source requirements

`spec/milestones/M08.md` M8.29 (amendments and restatements), M8.30 (point-in-time), M8.31
(availability caveat), M8.67 (point-in-time API is mandatory), M8.72 (low-latency caveat).

## Decision

1. **Two timestamps, kept apart:** the regulator's `accepted_at` and our `first_observed_at`. The
   moment a fact or event is KNOWABLE is `max(accepted_at, first_observed_at)`, the conservative rule
   the spec recommends when a true dissemination time is not captured. With no acceptance time only
   our own observation is used, never the filing date (a date is not a time of day). We do not claim
   sub-second tradable availability.
2. **Version history per fact key** (metric, period, unit): a later filing that reports a DIFFERENT
   value starts a new version from ITS knowledge time and ends the earlier one; a later filing that
   repeats the same value only confirms. Nothing is deleted. Derived values are their own series
   and carry the latest of their inputs' knowledge times.
3. **Reads take a mode, and `as_of` alone means point in time.** `knowledge_mode` is
   `point_in_time` or `latest`; a request that contradicts itself is refused with 422, never
   resolved quietly one way. Timestamps without a zone are refused.
4. **The leak guard works by removal.** For a point-in-time read, every fact version that became
   knowable after `as_of` is dropped BEFORE the version history is built. A later filing therefore
   cannot supply the value, cannot end the earlier version, and cannot appear as a confirmation.
   Served fields are derived from the history the read could see: the stored `SUPERSEDED` status
   describes today and is never served to a point-in-time read.
5. **Trailing-twelve-month and the timeline obey the same rule.** TTM is computed on read from the
   quarters the mode can see; events are filtered by the same knowledge time.
6. **KNOWN LIMIT: backfilled history.** A bulk import observes every old filing now, so under rule 1
   its history becomes knowable at the import time and a past-date point-in-time read finds nothing
   for it. This is correct under the conservative rule and is stated by the import command on every
   run. An explicit, flagged backfill policy (for example a `BACKFILLED` observation using
   `accepted_at`, labelled as not independently observed) is NOT built and needs its own decision
   before any backtest relies on imported history.
7. **A second known limit:** quarter derivation currently uses the earliest-known version of each
   operand, so a restated operand in a later filing is not yet honoured in a derived quarter.

## Alternatives considered

* Use the filing date as the knowledge time. Rejected: a date can place a value hours before it was
  public.
* Filter after building the history. Rejected: the history itself would leak the existence of the
  restatement (an end-of-life time, a confirmation).
* Use `accepted_at` alone for backfill now. Deferred (decision 6): it deviates from M8.31 and needs
  an explicit, visible policy rather than a quiet default.

## Consequences

Past-date reads on imported history are empty until the policy exists; the latest-known view is
complete. Every consumer must pass `as_of` (or `point_in_time`) to get research-safe answers.

## Security/risk impact

The failure this prevents is look-ahead bias in research that would otherwise look profitable.

## Migration/rollback

No data is migrated: `knowledge_start` is computed, and the supersession pass is recomputed on every
run.

## Revisit trigger

The backfill policy, an independently captured dissemination timestamp, amendment lineage
(`amendment_of`), or the M12 backtest engine becoming a consumer.

## Verification sources

`spec/milestones/M08.md` M8.29-M8.31, M8.67, M8.72;
`apps/api/tests/integration/test_fundamentals_api_postgres.py`
(`test_a_read_as_of_before_the_restatement_cannot_see_it_in_any_form`, the TTM and events
equivalents), `test_fundamentals_normalize_postgres.py`, `test_fundamentals_bulk_postgres.py`
(`test_backfilled_history_is_known_only_from_the_import_the_documented_limit`).
