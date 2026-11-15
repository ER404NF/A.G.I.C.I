# ADR-0013 --- Provider symbols are mappings, not identity

Status: Accepted

Date: 2026-09-21

## Context

Every data provider spells the same instrument differently and has its own availability and tradability flags. Treating a provider's symbol as the instrument couples our identity to one vendor's quirks.

## Source requirements

`spec/milestones/M03.md` M3.5.7, M3.8, M3.11.6.

## Decision

Provider identity lives in `provider_instruments` (provider id, provider symbol, optional provider asset id, status, tradable/data-available flags, first/last seen) linked to the canonical UUID. Field authority is attribute-specific: venue MIC from the ISO registry, CIK from the SEC, current KAP company code from the KAP snapshot, the Alpaca tradable flag from Alpaca only. Provider availability is temporal and never deletes identity. Provider asset ids and raw provider metadata are never returned by the API.

## Consequences

Adding a provider means adding mappings, not changing identity. The API can say "data available" without leaking provider internals. Some enrichment (Alpaca, Coinbase, ECB, Treasury) is not built yet; the schema already accommodates it.
