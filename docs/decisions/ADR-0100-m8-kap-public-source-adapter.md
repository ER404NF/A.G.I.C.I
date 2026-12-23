# ADR-0100 --- M8: KAP through the MKK VYK API

Status: Accepted (2026-12-13). Replaces the public-page assumption of M8.41 for this build.

## Context

M8.41 found no documented KAP developer API and planned public-page ingestion. MKK has since published the KAP VYK
OpenAPI document (a copy is the fixture `tests/fixtures/data/mkk/vyk_openapi_0.0.1.json`; ADR-0067).

## Decision

1. KAP is read through `KapSourceAdapter` (`disclosures`, `disclosure_detail_raw`, `download_attachment`), which the
   `MkkRestClient` implements. No page is scraped and no access control is worked around.
2. The bytes received are stored before parsing. A shape change fails loudly and keeps them.
3. Attachments are fetched only through the API's own download operation; any other URL is recorded, never fetched.
4. The contract gives no formats and almost no code lists. `FR` (type) and `ODA` (class) are its examples. The time,
   consolidation, period and event-type readings in `sources/kap/parser.py` are **project assumptions** verified only
   on synthetic payloads.
5. Financial facts, presentation currency and scale are **not** read: they sit in `flatData`/`presentation`, whose
   content the contract does not describe.

## Consequences

The live adapter needs an approved MKK account (OWNER-ACTIONS 2f). The first real responses must be compared with the
assumptions in point 4 before any KAP figure is relied on. There is no item-search source, so M8.45 cannot be
violated.
