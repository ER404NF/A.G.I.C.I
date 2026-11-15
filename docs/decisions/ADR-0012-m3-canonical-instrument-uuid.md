# ADR-0012 --- Canonical instrument UUID is the only identity

Status: Accepted

Date: 2026-09-21

## Context

Tickers change, are reused by different issuers, differ per provider (`BRK.B`, `BRK-B`, `BRK/B`, `.IS` suffixes) and disappear on delisting. Watchlists, backtests and the AI layer all need a reference that survives that.

## Source requirements

`spec/milestones/M03.md` M3.0, M3.5.3, M3.8.2, M3.12.8.

## Decision

Every instrument has an immutable UUID (`instruments.instrument_id`). A display symbol is presentation metadata, never a key. Symbol history lives in `instrument_aliases` with validity ranges; a former symbol stays resolvable (`FORMER_SYMBOL`) but is not a current identity. Two UUIDs are only ever combined by a person approving a reconciliation candidate: the OLD UUID survives, the new one is retired with an `instrument_redirects` row so it still resolves. Code that needs an id from text uses `resolve_symbol()` (RESOLVED / AMBIGUOUS / NOT_FOUND / INACTIVE); an LLM may never invent an id.

## Consequences

A symbol change needs no watchlist migration. Name similarity alone never merges anything. Every API that takes an instrument takes its UUID, never a ticker. The cost is a resolver step wherever a human types a symbol.
