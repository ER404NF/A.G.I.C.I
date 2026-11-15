# ADR-0028 --- M9 news item versus market event

Status: Accepted

Date: 2026-10-19

## Context

When the Fed decides, there is an official release and articles from several publishers. Those are
many pieces of text about one thing that happened. Treating each article as "the event", or the event
as "the article", makes every later feature (clustering, charts, AI evidence, backtests) wrong in a
different way.

## Source requirements

`spec/milestones/M09.md` M9.10 (news item vs market event), M9.11 (news schema), M9.12 (event schema),
M9.42 step 1 (freeze the terminology).

## Decision

1. **Three words, three things.** An *observation* is one sighting of one item exactly as fetched
   (`raw_news_observations`, immutable). A *news item* is ONE source's published item and its
   history (`news_items`, `news_revisions`). A *market event* is the underlying real-world event
   (`market_events`), joined to the items about it by `market_event_news`. They are never collapsed
   into one table.
2. **An item belongs to exactly one source.** Two publishers running the same story produce two
   items. That similarity is evidence about an event, used later by clustering, never a reason to
   merge items.
3. **The event schema exists, the logic does not.** `market_events` and its join table are created
   now, as the spec defines them, so later steps (classification, clustering) have a home. Nothing
   writes to them yet; `confidence` is categorical, never a fabricated probability.
4. **The company timeline from M8 is a different, already-built thing:** `company_events` (ADR-0027)
   holds regulatory filings as events. How the two relate (a filing is an official source of an event)
   is decided when SEC events are connected to M8 filings (M9.42 step 13), not before.

## Alternatives considered

* One `news` table where an item may point to a parent. Rejected: it hides the many-to-one shape and
  invites merging by accident.
* Create `market_events` only when clustering exists. Rejected: the schema is fixed by the spec and
  cheap; deferring it only delays the review of the shape.

## Consequences

Some queries need a join (an event's articles). In return, "one event, many items" is a fact of the
schema, not a convention.

## Security/risk impact

None beyond data quality: the failure prevented is double-counting one story as several independent
confirmations.

## Migration/rollback

Migration `a1c3e5f70012` creates the tables (up/down/up verified, `alembic check` clean).

## Revisit trigger

Clustering (M9.17), the first official-source adapter, or any proposal to store event text.

## Verification sources

`spec/milestones/M09.md` M9.10-M9.12; `apps/api/tests/integration/test_news_ingest_postgres.py`
(`test_an_item_is_never_merged_with_another_sources_item`).
