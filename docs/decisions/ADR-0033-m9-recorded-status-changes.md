# ADR-0033 --- M9 corrections, retractions and deletions are recorded by a person, as versions

Status: Accepted

Date: 2026-10-19

## Context

ADR-0030 kept every version of an item and left three statuses (`CORRECTED`, `RETRACTED`,
`DELETED_AT_SOURCE`) unset, because nothing in a feed says them: a publisher editing a headline is not
necessarily correcting it, and an item that drops out of a feed has rolled off a window, it has not
been withdrawn. M9.18 still needs a retraction to leave the original in place and to show when each
claim became available. While building this, a second gap showed up: a point-in-time list served the
item's *current* headline and status, so a view as of a moment before a correction still showed the
correction.

## Source requirements

`spec/milestones/M09.md` M9.11 (statuses; corrections create revisions), M9.14 (point in time),
M9.18 (a retraction does not delete the original; replay shows when the claim and the retraction became
available), M9.47 (preserve corrections and retractions).

## Decision

1. **A status change is a version.** Recording a correction, retraction, deletion or restore adds a
   `news_revisions` row that carries the item's text unchanged, the new `status`, `basis = OPERATOR`,
   a `note` and the time it was recorded. Nothing earlier is edited or removed.
2. **Every version carries the status the item had as of that version** (`status`, `basis`, `note` on
   `news_revisions`; `basis` is `PUBLISHER_FEED` for what the collector saw and `OPERATOR` for what a
   person recorded). A past view reads the latest version observed by that moment, so its headline,
   status, revision number and "last seen" are the ones knowable then.
3. **Only a person records `CORRECTED`, `RETRACTED` and `DELETED_AT_SOURCE`, and always with a note.**
   The collector sets `ACTIVE` on first sight and `UPDATED` when a publisher changes the text. It never
   infers the other three. A recorded status is sticky: a later edit by the publisher adds a version
   but keeps the recorded status until a person records another.
4. **History only grows forward.** A change cannot be recorded earlier than the latest version already
   observed, and cannot repeat the current status.
5. **A mistake is undone by another record.** `restored` appends a version that returns the item to what
   the feed alone says (`UPDATED` if the publisher ever changed the text, otherwise `ACTIVE`); the
   mistaken record stays in the history.
6. **In a point-in-time view, search and the "changed after publishing" filter judge the version known
   then,** and a note learned only later (an out-of-order sighting) is left out.
7. The command is `trading-platform news mark <news_id> corrected|retracted|deleted-at-source|restored
   --note "..."`; `news find` looks an item up.

## Alternatives considered

* Infer a retraction from a headline starting "Correction:" or "Retracted:". Rejected: a notice about
  another item would mark the wrong one, and a wrong retraction in a research record is worse than a
  missing one. A flag for human review may come later; it would not change a status.
* Treat an item missing from a later feed fetch as deleted. Rejected: feeds are windows.
* A separate `news_status_events` table. Rejected: M9.18 and M9.11 say corrections create revisions;
  one chain is easier to replay than two that must be merged by time.

## Consequences

A retraction is only as timely as the person who records it, and its availability time is the time it
was recorded, not the time the publisher withdrew the story. That is deliberate: it is when this system
could have known. Items imported in bulk later would show a retraction from import time only (ADR-0029).

## Security/risk impact

The command writes the research record and needs shell access to the database. The note is plain text
shown escaped in the UI. No credentials are involved.

## Migration/rollback

Migration `a1c3e5f70014` adds the three columns with defaults, sets `UPDATED` on existing revisions
after the first (every existing revision came from the collector) and adds two CHECK constraints. The
downgrade drops them; recorded retractions would be lost with the columns, so back up first if any
exist.

## Revisit trigger

A source that states corrections or withdrawals in a machine-readable way (a structured field, not a
headline), or a second person using the record, which would need an author on each change.

## Verification sources

`spec/milestones/M09.md` M9.11, M9.14, M9.18;
`apps/api/tests/integration/test_news_corrections_postgres.py`,
`apps/api/tests/integration/test_news_api_postgres.py`
(`test_a_point_in_time_read_serves_the_version_known_then_not_the_latest`,
`test_a_retraction_is_visible_from_the_moment_it_was_recorded_and_not_before`).
