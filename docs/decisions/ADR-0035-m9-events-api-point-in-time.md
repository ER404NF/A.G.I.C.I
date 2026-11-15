# ADR-0035 --- M9 events API: what a past view may contain

Status: Accepted

Date: 2026-10-19

## Context

M9.36 lists `GET /events`, `/events/{id}`, `/events/{id}/sources` and
`/instruments/{id}/events`. An event has three kinds of content that become knowable at different
moments: the event itself, the news items about it (which can be corrected after the fact), and the
links that say which company or instrument it concerns. M9.14 and the point-in-time tests require that
a read "as of" a moment shows none of what came after. ADR-0029 and the fix recorded in
`docs/evidence/M09.md` (the news list once served a later headline under `as_of`) show how easily a
past view leaks through a column that holds "now".

## Source requirements

`spec/milestones/M09.md` M9.10, M9.12, M9.14, M9.19, M9.32, M9.36, M9.41 ("revision leakage",
"point-in-time feature assertion").

## Decision

1. **`as_of` alone means point in time,** on all four routes. An event whose
   `first_public_observed_at` is after it is not listed, and its detail and sources answer 404.
2. **An item is visible from its own `first_observed_at`, as the version that existed then.** The
   source count, the headline (the primary item's) and the sources list are all computed from that
   view, so a correction made later changes none of them. Items about an event are not "the event's
   confirmation": the response says that several items from one outlet or a syndicated copy are not
   independent (M9.47).
3. **A link is visible from the moment it existed.** A link made by an exact rule from data the event
   carried (`EXPLICIT_SOURCE_ID`, `CANONICAL_REGISTRY`, `CONTEXT_QUALIFIED_SYMBOL`) is as old as the
   event: the rule would have given the same answer then. A link a person or a text matcher made
   (`MANUAL_REVIEW`, `NER_CANDIDATE`) is as old as its row. So a later manual link, or a later
   correction of a link, never rewrites an earlier view.
4. **An instrument's events are its own and its issuer's, on the day.** `GET
   /instruments/{id}/events` returns events linked to the instrument (scope `INSTRUMENT`) and events
   linked to an issuer that issued the instrument on the day of the event (scope `ISSUER`), using the
   issuer registry's valid-from and valid-to dates. An instrument that stopped being the issuer's does
   not receive later events. A retired instrument id (a merge) resolves to the instrument that replaced
   it, reports the id it was reached by, and also finds events linked to any id that now means it.
5. **Pagination is by cursor**, `(first_public_observed_at, coalesce(event_time, first_public_observed_at),
   event_id)`, the same three-part key as the news feed, so events first seen in one batch come in event
   order and a feed that grows while read neither repeats nor skips one.
6. **`event_type` is validated against the taxonomy;** an unknown type is a 422, not an empty list, so
   a typo cannot read as "no events".

## Alternatives considered

* Read the links as they are now and hide them by event time. Rejected: a link added later by a person
  would appear in an earlier view.
* One flat list of items per instrument. Rejected: an event and the items about it are different
  things (M9.10) and the item list is already the news feed.
* Hide all links created after `as_of`. Rejected: the bridge creates exact links when it runs, which
  can be long after the event; that would make events vanish from instrument views for no reason.

## Consequences

An exact link depends on the registry data that was current when the bridge ran; if the issuer
registry later learns that an instrument existed earlier, re-running the bridge adds that link and it
appears as old as the event. That is the same limit as ADR-0029 for imported history. The
relationship filter on issuer links is a guard for future relationship types; only `ISSUER` exists.

## Security/risk impact

Read-only, owner-only, no new inputs beyond ids, enumerated types and timestamps. Headlines are
displayed escaped by the client.

## Migration/rollback

No schema change.

## Revisit trigger

The first non-exact link method in use; an event with items from several publishers (clustering); or
a need to replay a view in order rather than to read one (M9.28).

## Verification sources

`spec/milestones/M09.md` M9.14, M9.19, M9.36; `apps/api/tests/integration/test_events_api_postgres.py`
(`test_a_read_as_of_a_moment_sees_only_the_events_first_public_by_then`,
`test_a_past_view_shows_the_version_of_the_item_that_existed_then`,
`test_an_item_published_later_about_the_event_is_not_in_an_earlier_view`,
`test_a_link_a_person_made_later_is_not_part_of_an_earlier_view`,
`test_an_instrument_that_stopped_being_the_issuers_does_not_get_later_events`).
