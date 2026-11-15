# ADR-0030 --- M9 immutable revisions

Status: Accepted (points 3 and 4 are carried out by ADR-0033)

Date: 2026-10-19

## Context

Publishers fix typos, add detail, change headlines and sometimes retract. Research that replays the
past has to see what was claimed when, including the claim that was later withdrawn.

## Source requirements

`spec/milestones/M09.md` M9.11 (statuses), M9.18 (corrections and retractions).

## Decision

1. **`news_items` holds the CURRENT state, `news_revisions` holds every version.** A change to an
   item's published title or summary adds a revision (number + 1, with the time we observed it, the
   content hash and the sighting that showed it); the earlier revisions are never edited or deleted.
2. **What counts as a change** is the title and summary, compared by a hash that ignores whitespace and
   Unicode form only. A re-fetch of an unchanged item adds a sighting and moves `last_observed_at`,
   not a revision.
3. **Statuses:** `ACTIVE`, `UPDATED`, `CORRECTED`, `RETRACTED`, `DELETED_AT_SOURCE` (CHECK-constrained).
   A content change sets `UPDATED`. The other three need an explicit signal (a publisher's correction
   notice, a retraction, a disappearance) that no collector emits yet; nothing infers them from a
   changed headline.
4. **A retraction never deletes the original.** When it is built it will add a revision and set the
   status; both the original claim and the later retraction keep the time each became available.
5. **An older sighting arriving late cannot rewrite the current state.** It is stored as an
   observation and flagged, and creates no revision.

## Alternatives considered

* Overwrite the item and keep an audit log. Rejected: the history is the evidence, not a side effect.
* Infer `CORRECTED` from a changed headline. Rejected: a rewrite is not necessarily a correction.

## Consequences

Reading an item's history is a join. Disk use grows with real edits only.

## Security/risk impact

None beyond data quality.

## Migration/rollback

Created with the news tables (migration `a1c3e5f70012`).

## Revisit trigger

The first source that publishes corrections or retractions explicitly.

## Verification sources

`spec/milestones/M09.md` M9.11, M9.18; `apps/api/tests/integration/test_news_ingest_postgres.py`
(`test_a_changed_title_adds_a_revision_and_the_original_claim_stays`,
`test_whitespace_and_case_of_unchanged_words_are_not_a_revision`).
