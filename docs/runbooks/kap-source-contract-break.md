# Runbook: the KAP (MKK) contract no longer matches

**Signal:** `ProviderSchemaDrift` (a field appeared or changed type) or `KapContractError` (a value the parser does
not read, for example the `time` format); `trading-platform fundamentals status` lists the failed parse.

1. Do not retry in a loop: the same bytes fail the same way.
2. The response is already stored (`raw_artifacts`, `parser_status = FAILED`, `source = KAP`); read it from the raw
   store by its SHA-256.
3. Compare with `tests/fixtures/data/mkk/vyk_openapi_0.0.1.json` and the portal's current document. Save a new copy
   beside the old one; never overwrite it.
4. Change `providers/mkk/models.py` or `fundamentals/sources/kap/parser.py`, add the real shape as a test fixture
   (remove anything personal), and bump `KAP_PARSER_VERSION`.
5. Ingest the disclosure again. Ingestion is idempotent.

Never guess a publication time, never replace it with the crawl time, never drop an unknown field silently.
