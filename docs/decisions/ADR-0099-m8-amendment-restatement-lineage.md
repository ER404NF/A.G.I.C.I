# ADR-0099 --- M8: amendment and restatement lineage

Status: Accepted (2026-12-13).

## Context

M8.29 keeps every version of a filing and of a value; M8.99 asks for the lineage decision.

## Decision

1. **Values:** a later filing never edits a stored fact. A restated value is a new fact; the earlier one gets
   `knowledge_end` and `SUPERSEDED` within one mapping version (ADR-0025).
2. **Filings (SEC):** `amendment_of` points an `/A` filing at the newest earlier non-amendment filing of the same
   issuer, source, base form and report period end. Without a period end, or without a stored original, it stays
   unlinked: nothing is guessed.
3. **Filings (KAP):** `amendment_of` comes only from the disclosure's `relatedDisclosureIndex`, for the same issuer.
4. A link is written once and never moved.

## Consequences

An original that arrives after its amendment links on the next ingestion of that issuer (SEC). A KAP correction that
arrives first stays unlinked; re-linking it is not built.
