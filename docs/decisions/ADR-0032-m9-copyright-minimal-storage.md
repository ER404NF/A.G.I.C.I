# ADR-0032 --- M9 copyright-minimal storage

Status: Accepted

Date: 2026-10-19

## Context

The platform reads news to find and date events, not to republish journalism. A commercial publisher's
article text is theirs; storing and showing it is a rights question the project has not answered for
any source.

## Source requirements

`spec/milestones/M09.md` M9.9 (evidence model and default copyright policy), M9.46 (source terms).

## Decision

1. **Default: store metadata, hashes and source URLs.** Each source in the registry has a
   `copyright_policy`: `METADATA_ONLY` (the default) or `STORE_PAYLOAD`.
2. **The hash is always recorded.** Every sighting is a `raw_news_observations` row with the payload's
   SHA-256, its length and the fetch metadata, so an item can later be shown to be unchanged without
   keeping its text.
3. **The bytes are kept only for a `STORE_PAYLOAD` source,** in the same content-addressed,
   atomically-written store used for filings (ADR-0022), referenced by `payload_ref`. For
   `METADATA_ONLY` the reference is NULL. Switching a source to `STORE_PAYLOAD` is a deliberate,
   recorded act (it will need a note of the terms it was based on).
4. **Official public sources are where payload storage is expected** (regulators, central banks and
   statistics offices publish for reuse); commercial publishers stay metadata-only unless their terms
   are reviewed and permit more.

## Alternatives considered

* Store everything and decide later. Rejected: the cost of un-storing is higher than of storing later.
* Never store payloads. Rejected: official sources are fine to keep and reprocessing needs the bytes.

## Consequences

Re-parsing a metadata-only item is not possible from storage; only its hash and extracted fields
survive. That is the price of not mirroring articles.

## Security/risk impact

Less stored third-party content, less to leak or to be wrong about.

## Migration/rollback

Created with the news tables (migration `a1c3e5f70012`); the policy defaults to `METADATA_ONLY`.

## Revisit trigger

A source whose terms have been reviewed, or a feature that needs full text (AI evidence, M9.29).

## Verification sources

`spec/milestones/M09.md` M9.9; `apps/api/tests/integration/test_news_ingest_postgres.py`
(`test_the_bytes_are_kept_only_where_the_sources_rights_allow_it`).
