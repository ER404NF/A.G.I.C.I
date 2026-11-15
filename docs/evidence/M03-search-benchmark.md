# M3.11.10 search performance benchmark

Reproduce (synthetic corpus in a throwaway schema, dropped afterwards; no provider, no network):

```bash
cd apps/api && uv run python ../../scripts/bench_instrument_search.py --instruments 100000
```

Run on the developer machine (Windows 11, local PostgreSQL 18, warm cache), seed 7.
This is a project measurement on synthetic data, not a guarantee for other hardware or real data.

| Corpus | Value |
|---|---|
| instruments | 100,000 (95% ACTIVE) |
| aliases | 300,000 (listing, Nasdaq, provider spellings) |
| load | 39.6 s |
| `rebuild_search_index` (real code) | 61.9 s (a Python row loop: acceptable for an import-time rebuild, worth batching if the universe grows) |

Latency of `InstrumentSearchService.search` (SQL + Python ranking, one session, 300 queries):

| query kind | n | p50 ms | p95 ms | max ms |
|---|---|---|---|---|
| exact symbol | 60 | 17.9 | 19.4 | 65.2 |
| symbol prefix | 60 | 14.2 | 15.9 | 44.6 |
| name prefix | 60 | 15.8 | 19.0 | 19.6 |
| misspelled name (fuzzy) | 60 | 48.4 | 55.3 | 56.2 |
| Turkish ASCII text | 30 | 16.7 | 18.1 | 18.6 |
| no match | 30 | 21.7 | 22.5 | 22.6 |
| **all** | 300 | **17.7** | **51.4** | 65.2 |

Targets (M3.11.10): DB p50 <= 50 ms, p95 <= 150 ms -> **met** (p50 17.7 ms, p95 51.4 ms). The
figures include Python ranking, so they over-state pure database time. The API-level target (p95 <=
250 ms) was NOT measured separately.

Query plans (`EXPLAIN (ANALYZE, BUFFERS)`), all index-driven:

- exact symbol: Index Scan on `idx_instrument_search_symbol_exact`, 0.015 ms.
- name prefix: Bitmap Index Scan on `idx_instrument_search_name_trgm`, 2.3 ms.
- fuzzy name (`'globx' <% normalized_name`): Bitmap Index Scan on the trigram GIN index (4,607
  candidates), heap recheck, top-N sort, 22.7 ms. This is the heaviest statement and the one to watch;
  the GIN index was kept because the measured latency is within target (the spec asks for evidence
  before switching to GiST, and none was needed).
