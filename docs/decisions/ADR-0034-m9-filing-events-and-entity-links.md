# ADR-0034 --- M9 SEC filings become news items and events, tied to companies by explicit identifier

Status: Accepted

Date: 2026-10-19

## Context

M9.5 says M8 parses filings and M9 wraps each in an event envelope (type `REGULATORY_FILING`, CIK,
accession, form, accepted time, URL, linked company and instrument, first-observed time). M9.19 says
how a company is found: an explicit source identifier first, then a canonical alias registry, then a
symbol only in context, then a name found in text, then a person; and never a bare token such as
`CAT`. M9.42 steps 12-13 and 21 ask for SEC events connected to M8 filing identities and to the
canonical companies. Fetching SEC feeds directly still waits on the owner's decision about a declared
contact address, but M8 already holds the filings, their acceptance times and when this system first
saw them.

## Source requirements

`spec/milestones/M09.md` M9.5, M9.10, M9.12, M9.14, M9.19, M9.20, M9.32, M9.33, M9.42 (12, 13, 21, 23).

## Decision

1. **The bridge reads M8's `company_events`** (source `SEC`, type `REGULATORY_FILING`), never the
   network, and produces for each filing: one news item, one market event, one join row, and links.
   Run by `trading-platform news filings`; running it again changes nothing.
2. **The item's source is `sec_filings`,** official (`PRIMARY_REGULATOR`), metadata only. It is defined
   in code, not in `news_sources.yaml`, because it has no feed to poll; syncing the file never
   disables it and the file may not claim its id. Its headline ("Initech Software Inc. filed 8-K") and
   snippet are made from our own records, not from publisher text, and the source's name says so.
3. **The item is identified by the accession number** and published at the regulator's acceptance time
   (an explicit offset). **It was first observed when this system first knew of the filing:**
   `max(accepted_at, observed_at)` of the company event, not when the bridge ran, so a point-in-time
   read agrees with M8 about when the filing was knowable (ADR-0025). A filing M8 imported in bulk is
   knowable only from the import (ADR-0029).
4. **A correction is a new version of the same item** (observed when the bridge saw the corrected
   event) and never a new item or a moved first sight; the event's time follows the regulator's
   corrected acceptance time and its `first_public_observed_at` never moves.
5. **The filing is the event, the item is its record.** `market_events` gets `REGULATORY_FILING`,
   confidence `STRUCTURED_PRIMARY` (a structured field the primary source itself published), the item
   as `primary_source_news_id`, and the join row.
6. **Links are rows in `event_entity_links`** with the entity type (issuer or instrument), the method
   and what was matched. The issuer is linked by the CIK the filing carries (`EXPLICIT_SOURCE_ID`).
   The instrument is linked from our own issuer registry (`CANONICAL_REGISTRY`) **only when the issuer
   had exactly one instrument valid on the day of the filing**; with none or several the event links
   the issuer only. An issuer without a CIK is not bridged.
7. **The vocabularies are fixed and enforced by the database:** event types are exactly the M9.20
   taxonomy v1 (27 types; M9.6's `CENTRAL_BANK_REGULATION` is an example and the later explicit list
   governs); confidence is `STRUCTURED_PRIMARY`, `REPORTED` or `INFERRED`; methods are the five rungs
   of M9.19.

## Alternatives considered

* Poll the SEC feeds in M9 and parse there. Rejected: it duplicates M8 and waits on the contact
  decision; the bridge works from filings already stored and will take SEC feed items too.
* Link by ticker found in text. Rejected: M9.19 and M9.47 forbid naive ticker matching, and a filing
  carries a better identifier.
* One polymorphic `(entity_type, entity_id)` column without foreign keys. Rejected: two typed foreign
  keys and a CHECK keep a link pointing at a real row.
* Take the item's first-observed time from the bridge's run. Rejected: it would make a filing look
  late and break agreement with M8's point-in-time reads.

## Consequences

Filings appear in the news feed beside publisher items, marked official. Item-level entity links for
text-derived news (names, context-qualified symbols) are not built; events are the unit that carries
links. The instrument rule uses the issuer registry's effective dates, so a ticker change or a second
share class is handled by that registry's data, not guessed here.

## Security/risk impact

Read-only over local data; no network, no credentials. Headlines are built from the issuer's legal
name, which comes from M8's parsed data and is displayed escaped like any other text.

## Migration/rollback

Migration `a1c3e5f70015` creates `event_entity_links` and adds CHECK constraints to the (empty)
`market_events`. The downgrade drops them and any links with the table; the items and events the
bridge made can be rebuilt by running it again.

## Revisit trigger

SEC feed items arriving through M9 itself; a second issuer-instrument shape (dual listing) that M8's
registry represents differently; or text-derived news needing item-level links.

## Verification sources

`spec/milestones/M09.md` M9.5, M9.19, M9.20;
`apps/api/tests/integration/test_news_filing_events_postgres.py`; a live run of the real
`news filings` command over seeded data in a scratch schema.
