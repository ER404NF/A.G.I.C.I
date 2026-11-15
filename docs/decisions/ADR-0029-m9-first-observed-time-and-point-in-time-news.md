# ADR-0029 --- M9 first-observed time and point-in-time news

Status: Accepted

Date: 2026-10-19

## Context

A publisher says when it published. We can only know when WE first saw it. A backtest that trusts the
publisher's clock uses information the system did not have yet; one that trusts a missing or
zone-less timestamp guesses.

## Source requirements

`spec/milestones/M09.md` M9.0 (the five timestamps), M9.13 (time normalization), M9.14 (point-in-time
rule).

## Decision

1. **Five times, kept apart:** `published_at` (the publisher's claim), `source_updated_at` (its
   update/correction claim), `first_observed_at` (when our collector first saw the item),
   `ingested_at` (when it was persisted) and `effective_at` (the real-world event time, on events).
   Nothing is merged or substituted for another.
2. **For live-collected news, `available_to_system_at = first_observed_at`,** whatever the publisher
   says. It is written once at the first sighting and never moved: a later or earlier-arriving
   sighting cannot change it (a late-arriving older sighting is recorded and flagged
   `OBSERVED_OUT_OF_ORDER`, and changes nothing about the item).
3. **Historical imports without a real observation time are RECONSTRUCTED.** The availability time
   must be supplied explicitly and is labelled; a dataset that uses any reconstructed input is
   labelled reconstructed, and every backtest on it must say so (`availability.py`).
4. **A publisher's timestamp is normalized without guessing.** An explicit offset (ISO 8601, RFC 822/
   2822 zones, GDELT's compact form) is exact. A bare local time becomes UTC only if the source's
   registry entry declares its zone, and is marked `DECLARED_ZONE`. A bare time with no declared zone
   gets NO UTC value (`published_at` is NULL, confidence `UNKNOWN_ZONE`): UTC is never silently
   assumed. The original text, the declared zone, the confidence and the parser version are stored.
   Daylight-saving gaps and repeats, implausibly old times and times from the future are flagged.
5. **Leakage is a hard failure.** `assert_no_lookahead(inputs, decision_time)` raises
   `LeakageError` naming every input available after the decision time, so a dataset build fails
   instead of warning (M9.14: "FAIL DATASET BUILD").

## Alternatives considered

* Use `published_at` for availability. Rejected: it is the publisher's claim, often earlier than our
  sighting and sometimes wrong or absent.
* Assume UTC when no zone is given. Rejected: it is wrong for local-time sources (KAP) by hours.

## Consequences

Items from a source with bare local times and no declared zone have no `published_at`; they still sort
and join by `first_observed_at`. Collector clock accuracy matters: it is the availability clock (the
spec asks for UTC with NTP and a monitored offset; that monitoring is not built).

## Security/risk impact

The failure prevented is look-ahead bias in research.

## Migration/rollback

No data is migrated.

## Revisit trigger

A source with a timestamp format the parser does not know, the collector clock-offset monitor, or
the first dataset builder that consumes `assert_no_lookahead`.

## Verification sources

`spec/milestones/M09.md` M9.0, M9.13, M9.14; `apps/api/tests/unit/news/test_news_domain.py`
(`TestTimestamps`, `TestAvailability`), `apps/api/tests/integration/test_news_ingest_postgres.py`
(`test_time_is_never_guessed`, `test_a_late_arriving_older_sighting_cannot_move_the_item`).
