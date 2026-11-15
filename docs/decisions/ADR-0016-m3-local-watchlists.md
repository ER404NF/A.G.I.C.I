# ADR-0016 --- Watchlists are local product state

Status: Accepted

Date: 2026-09-21

## Context

A provider's watchlist feature is neither portable nor authoritative, and a list must survive symbol changes and delistings.

## Source requirements

`spec/milestones/M03.md` M3.12.1-M3.12.10.

## Decision

`watchlists` and `watchlist_items` reference instrument UUIDs. There is no artificial count limit. Every query is scoped by the owner (another user's list is indistinguishable from a missing one). Mutations lock the list row, bump `version` in the same transaction, and rename/reorder carry `expected_version` (409 `WATCHLIST_VERSION_CONFLICT`). Adding twice is a no-op. Order uses spaced integers (1024 steps, transactional renumbering; no floats). DELETE archives (name freed, items kept). Export carries UUID plus human-recoverable identity; CSV cells are protected against spreadsheet formula injection. Import resolves by UUID, then stable identifier (CUSIP / CIK), then exact symbol + market, then provider mapping, and never by name; unresolved and ambiguous rows are reported, and `dry_run` defaults to true.

## Consequences

Lists keep working through ticker changes. Import is deliberately conservative: a ticker without a market is reported ambiguous rather than guessed.
