# Runbook: retrieval quality (not applicable yet)

M10 specifies a PostgreSQL keyword baseline for filings and news with an evaluation corpus
(M10.27-M10.31), and an optional semantic adapter only after the baseline is measured. **None of it is
built**: the tool `search_internal_evidence` (one of the four v1 tools that cannot be built yet) is blocked on data M8 does not store
(ADR-0057), so there is no retrieval to regress.

When it exists this file must say: where the corpus lives, how to run the benchmark, the metric and its
threshold, how to compare a change against the baseline, and what to roll back. Until then the only
evidence the assistant uses comes from the typed tools (bars, indicators, drawings, fundamentals,
filing lists, news and scheduled events), whose behaviour is covered by their own integration tests.
