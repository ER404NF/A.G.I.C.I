# ADR-0015 --- Search in PostgreSQL (pg_trgm + unaccent), no search engine

Status: Accepted

Date: 2026-09-21

## Context

Instrument search must be fast, typo-tolerant, Turkish-aware and available when every external source is down.

## Source requirements

`spec/milestones/M03.md` M3.11.1-M3.11.10.

## Decision

A rebuildable projection (`instrument_search_documents` / `instrument_search_aliases`) with GIN trigram indexes and market-specific normalization (explicit Turkish folding, never `str.lower()`). Retrieval is staged exact -> prefix -> fuzzy; ranking is a deterministic heuristic ladder (1000..300) with bonuses/penalties, not a probability. Names use `word_similarity` (whole-string similarity missed `appel` -> Apple), tuned against a golden set of 100+ queries with gates: exact ticker top-1 100%, punctuation aliases 100%, Turkish transliteration 100%, names >= 98% top-5. Query text is length-capped, control characters stripped, LIKE wildcards escaped and every value bound. No Elasticsearch/OpenSearch.

## Consequences

One database to operate. The projection must be rebuilt after imports (the refresh pipeline does). The 100,000-instrument performance benchmark (M3.11.10) is not yet measured.
