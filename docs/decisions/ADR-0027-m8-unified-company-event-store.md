# ADR-0027 --- M8 unified company event store

Status: Accepted

Date: 2026-10-18

## Context

Filings, and soon KAP disclosures and M9 news, are all "something happened to this company". One
timeline model keeps them in one place and one set of rules, instead of three tables that each
re-invent timestamps.

## Source requirements

`spec/milestones/M08.md` M8.32 (SEC event ingestion), M8.52 (unified event schema), M8.53 (timestamp
semantics), M8.82 (timeline UI); `spec/milestones/M09.md` (news reuses the event store).

## Decision

1. **One table, `company_events`** (M8.52), keyed by `(source, source_event_id)`. SEC filings write
   `source = SEC`, `source_event_id = accession`, `event_type = REGULATORY_FILING`. News and KAP add
   their own sources and types; nothing about the table is SEC-specific.
2. **The event id is derived** (UUIDv5 of source and source event id), so the same filing is the
   same event on every machine and every run.
3. **Dates that mean different things never share a column** (M8.53): `occurred_at` is the
   announcement (the regulator's acceptance time; absent when the source gave none, never replaced by
   the filing date), `observed_at` is when we first saw it, `effective_date` is what it is about
   (a report period end; for an 8-K, the event date), and event-specific facts (form, item numbers,
   filed date, period start, amendment flag) are in `payload`.
4. **An event is a view of its source row, so it is rebuilt, not edited.** Syncing is idempotent;
   a corrected filing updates the descriptive fields; `observed_at` and `created_at` are written once.
   Events are created when a filing is ingested (main file and history files) and `fundamentals
   events` rebuilds them for issuers loaded earlier.
5. **Instrument link only when unambiguous:** `instrument_id` is set when the issuer has exactly one
   current instrument, otherwise the event attaches to the issuer only.
6. **Point in time like everything else** (ADR-0025): an event is knowable from the later of its
   announcement and our first sight of it, and `as_of` hides what was not yet knowable.
7. **`supersedes_event_id` is reserved and unused.** It needs amendment lineage (`amendment_of`),
   which is not established.

## Alternatives considered

* A table per source. Rejected: three timelines to merge, three timestamp conventions.
* Store events only in the filings table. Rejected: news has no filing.

## Consequences

The Events view lists SEC filings today and will list news and KAP items beside them, distinguished
by the source badge and type.

## Security/risk impact

Event links are rendered only when they are https URLs; all reads are owner-only.

## Migration/rollback

Migration `a1c3e5f70011` creates the table (up/down/up verified). Events can be dropped and rebuilt
from filings with no loss.

## Revisit trigger

The first non-SEC source (KAP, M9 news), amendment lineage, or a need to store event text.

## Verification sources

`spec/milestones/M08.md` M8.32, M8.52, M8.53, M8.82; `apps/api/tests/unit/fundamentals/test_events.py`,
`apps/api/tests/integration/test_fundamentals_api_postgres.py` (the timeline tests),
`apps/web/src/features/fundamentals/components/fundamentals-panel.test.tsx`.
