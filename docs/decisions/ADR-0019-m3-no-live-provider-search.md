# ADR-0019 --- No live provider calls in the search request path

Status: Accepted

Date: 2026-09-21

## Context

Searching by calling SEC, Nasdaq, KAP, Coinbase, Alpaca, ECB or Treasury live would be slow, rate-limited, unreproducible, and unavailable during an outage.

## Source requirements

`spec/milestones/M03.md` M3.11, M3.11.10, M3.30 boundaries.

## Decision

Search, details and watchlist APIs read only the local database. Ingestion is scheduled or manual and runs outside the request path; the HTTP client that fetches directory files lives under `data_sources` (the only place allowed to import one, enforced by a contract test). The frontend never fetches a source directly. Responses carry no price, change, volume, indicator, prediction or P/L field: response models are allowlists.

## Consequences

Search is fast, reproducible and available offline. Results are only as fresh as the last import; `master_as_of` and the doctor's snapshot ages say how fresh.
