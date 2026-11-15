# ADR-0037 --- M9 correcting entity links, and auditing what a person records

Status: Accepted

Date: 2026-10-19

## Context

M9.17 lists manual administrative actions on events (merge, split, change primary source, correct
entity link) and says all are audited. The filing bridge ties an event to a company by an identifier the
filing carries and to an instrument by the issuer registry (ADR-0034); both can be wrong or
incomplete. ADR-0033 let a person record a correction or retraction of an item but did not write an
audit event, although M1.23 says a person's security-relevant state change is audited, and the repository
already audits the equivalent decisions (instrument candidate approval, lifecycle changes).

## Source requirements

`spec/milestones/M09.md` M9.14, M9.17, M9.19, M9.47 ("don't delete"), M9.32; `spec/milestones/M01.md`
M1.23.

## Decision

1. **A wrong link is retracted, never deleted.** `event_entity_links` gains `retracted_at` and
   `retraction_note` (both set or both empty, by a CHECK). A link is visible from when it existed until
   it was retracted: the present views hide a retracted link; a view as of an earlier moment still shows
   it, because that is what was believed then.
2. **The right entity is added as a new row.** A person's link (`MANUAL_REVIEW`) carries a note and is
   available only from the moment it was added. A retracted link does not count toward "one live link
   per entity" (the unique indexes are partial on `retracted_at IS NULL`), so the right entity can be
   linked after the wrong one is retracted. Between the two a past view shows neither.
3. **Guards.** A note is required (at most 1000 characters); exactly one of an issuer and an instrument
   is named; the event and the entity must exist; a second live link to the same entity is refused; a
   link cannot be dated before its event was known; a retraction cannot be dated before the link
   existed (for an exact link, the event's availability; for any other, its own row).
4. **The bridge never overrides a person.** A retracted exact link keeps its stable id, so a re-run does
   not recreate it; and if a person already holds a live link to an entity, the bridge does not add a
   second for it (a re-run after the registry learned of the instrument would otherwise violate the
   unique index).
5. **Every change a person records is audited, in the same transaction:** `news.link_added`,
   `news.link_retracted` and, retrofitted from ADR-0033, `news.status_recorded`, with the actor type
   `cli`, the resource, and the note. The doctor warns about a manual link, a retraction or a recorded
   status change that has no audit event, and fails on a manual link with no note or a retraction dated
   before its link.
6. **Commands:** `news link list --event|--news` (retracted links included), `news link add <event>
   --issuer|--instrument --note`, `news link retract <link> --note`. There is no bulk retraction, on
   purpose.

## Alternatives considered

* Delete the wrong link. Rejected: a past view would change, and what was believed then is evidence.
* Update the link in place to the right entity. Rejected for the same reason, and it would hide that a
  correction happened.
* Audit only links, not status records. Rejected: the same standard applies to both, and the retrofit
  is one event.

## Consequences

A mistaken manual link is itself corrected by retracting it. An item-level link (a headline naming a
company) does not exist yet, so only events are corrected. The audit rows hold the note in their
metadata; the note is plain text a person wrote.

## Security/risk impact

The commands change the research record and need shell access to the database; each leaves an audit
event with no secrets. The API has no write route for any of this.

## Migration/rollback

`a1c3e5f70018` adds three columns, a CHECK and recreates the two unique indexes with the new predicate.
The downgrade restores the old indexes; any retracted links would then count again, so a rollback
with retractions on record can fail on a duplicate and should not be done lightly.

## Revisit trigger

Item-level links; a second user (an author on each change); or an event that clustering makes of
several items, which would add merge and split to these actions.

## Verification sources

`spec/milestones/M09.md` M9.17, M9.19; `apps/api/tests/integration/test_news_link_corrections_postgres.py`;
a live run of the real `news link` commands over seeded data in a scratch schema.
