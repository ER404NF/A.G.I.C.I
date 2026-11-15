# ADR-0066 --- M00 one provider HTTP layer: retry, rate limit, metrics, health, cache and strict payloads

Status: Accepted (foundation closeout, items 00-01 to 00-07)

Date: 2026-11-03

## Context

M0 built the mechanisms (`retry.py`, `rate_limit.py`, `health.py`, an in-memory Alpaca cache) and ten REST
clients, but never joined them: no client retried, only four had a limiter, three had `health()`, nothing
recorded the M0.47 metrics, SEC filing documents and Company Facts were not cached, and the SEC models
were filled from hand-picked keys so a changed payload could not be noticed (M0.46: "unknown provider
response field: store raw payload, fail mapper test, do not guess"). `M0-GO-NO-GO.md` carried items 15,
16 and 17 as PARTIAL for exactly this reason.

## Source requirements

`spec/milestones/M00.md` M0.37 (health), M0.38 (caching), M0.39 (retry), M0.40 (rate-limit
coordinator, `daily_request_budget`), M0.46 (failure modes), M0.47 (metrics, "expose at minimum"),
M0.8.8 (raw filing retrieval), M0.51 (go/no-go).

## Decision

1. **`data_sources/http.py` `ProviderHttp`** is the only way a REST adapter touches the network. It
   waits for the limiter before every attempt (a retry waits again), retries only safe reads on the
   M0.39 schedule (a POST only when the adapter declares it a read, as BLS's timeseries query is),
   honours `Retry-After` up to 30 seconds, never retries 401/403, and returns the final response
   without raising so each adapter's `raise_for_status()` is unchanged. A provider may remove 429
   from its retry set: the SEC does ("do not hammer SEC after a 403/429").
2. **Metrics** (`data_sources/metrics.py`): the ten M0.47 names with fixed label sets in a small
   thread-safe registry and a Prometheus text rendering, served by the owner-only
   `GET /api/v1/meta/data-source-metrics`. A closed list of error types and the fixed label sets mean a
   label can never carry a URL, query string or key (FRED's key is in its query). No metrics package is
   added. The registry is per process; the worker and the news collector have their own.
3. **Health** (`ProviderHttp.probe` / `health`): every adapter has a one-request, no-retry probe that
   uses only documented parameters. The reported error is the HTTP status or the exception type, never
   the exception message, because an httpx message contains the request URL.
4. **Rate limits re-checked against current documentation** (read 2026-11-03): FRED documents 120
   requests a minute and a 429 (the registry said none); the adapter limits itself to 100. BLS gets the
   daily budget M0.40 lists (20 unregistered, 450 registered, `DailyRequestBudget`); every attempt
   spends from it and an empty budget raises `QuotaExhausted` with the reset time. Providers that state
   no number (ECB, Frankfurter, GDELT, Fed RSS, Treasury) get none; none is invented.
5. **Cache** (`data_sources/cache.py`): bytes on disk keyed by URL with a SHA-256 sidecar verified on
   every read; a stale entry (past its TTL), an edited, truncated or half-written one is a miss. SEC
   filing documents (`/Archives/edgar/data/<cik>/<accession>/<document>`) are cached indefinitely,
   Company Facts for one hour, and submissions, the ticker map and the discovery feed never (they are how
   new things are found). `SecEdgarProvider.get_filing_document` retrieves a raw filing (M0.8.8).
6. **Schema drift**: the SEC Company Facts document and `filings.recent` are validated whole with strict
   types and forbidden extras (`STRICT_PROVIDER_CONFIG`); a surprise raises `ProviderSchemaDrift`, which
   names provider, document, field paths and error kinds and never a value. Unequal-length `recent`
   columns are an error (they used to read as "no value", hiding a truncated response). The column list
   comes from the SEC's API documentation and has NOT been compared with a live response, because
   requests to the SEC wait for a declared contact address (OWNER-ACTIONS #1); the first live call must
   do that comparison.
7. The news collector and the market-data Coinbase provider record into the same registry; the provider
   selector counts a fallback when it skips a DOWN provider for another.

## Alternatives considered

* `prometheus_client`. Rejected: a dict and a lock cover ten metrics, and the dependency would need a
  pin and an upgrade policy for nothing else.
* Retrying inside each adapter. Rejected: that is the ten-copies state this replaces.
* Serving a stale cache entry when the SEC refuses. Rejected: a silent stale answer is the failure
  M0.38's "refresh" exists to prevent; the caller sees the refusal.

## Consequences

Retry sleeps are real in production (up to 15 seconds for a failing provider), so callers that need a
fast failure pass `NO_RETRY`. The Alpaca 429 test now asserts five attempts on the schedule instead of
one raise, which is the M0.46 behaviour. Integration tests can now run one file at a time
(`tests/integration/conftest.py` registers every model; before, a single file failed to build the
schema).

## Security/risk impact

Positive: error text and metrics are scrubbed of URLs and keys by construction; the cache stores no
request headers (no contact address on disk); SEC 403/429 stops the loop.

## Migration/rollback

No schema change. `ProviderHttp` accepts an injected instance, so a test or a caller can substitute one.
The new route adds one OpenAPI path (contract regenerated).

## Revisit trigger

A second API process (metrics would need an aggregator); the first live SEC call (compare the model with
the real payload); a provider that publishes a limit we have none for.

## Verification sources

M0.37-M0.40, M0.46, M0.47 in `spec/milestones/M00.md`; https://fred.stlouisfed.org/docs/api/fred/errors.html
and series_observations (read 2026-11-03); https://data.ecb.europa.eu/help/api/data;
https://frankfurter.dev (FAQ); https://docs.cdp.coinbase.com/exchange/rest-api/rate-limits.
