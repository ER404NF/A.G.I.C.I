# ADR-0093 --- Rust migration, phase 2, slice 3: the Coinbase HTTP transport

Status: Proposed. The owner chose this slice on 2026-11-20 (after ADR-0092).

Date: 2026-11-20

## Context

With the candles core in Rust (ADR-0092), the remaining part of `coinbase_exchange.py` is the transport: one GET per
window, the status classification (429, 404, 401/403, other 4xx, 5xx), `Retry-After`, timeouts and network failures,
and the refusal of a bad product id or granularity before any request. Together with the worker (ADR-0091) this is
what a Rust backfill handler needs.

## Source requirements

`spec/milestones/M04.md` M4.19, M4.22-M4.23, M4.86, M4.98-M4.99 (error categories; only RATE_LIMIT and TRANSIENT
are retried); M0.47 (metrics never carry the URL); ADR-0090 (partial port).

## Decision

1. A crate `agici-coinbase-http`: `CoinbaseClient::fetch_bars(...)` does the same sequence as the adapter, with the
   same error categories, messages and `http_status`/`retry_after_seconds`, over reqwest with rustls. Public data
   only: no credentials are ever sent, the client carries no authentication code at all, and the only headers are
   `User-Agent` and `Accept`.
2. **Classification is shared with Python by test.** A pure `classify_status` function is compared with the adapter's
   own `_raise_for_status` over every status from 100 to 599 and a set of `Retry-After` forms.
3. **Where the core steps aside the client does not guess.** Invalid JSON is PARSE and a wrong shape is SCHEMA, as in
   Python. A well-shaped body with a cell that is not a JSON number is reported as UNKNOWN ("not supported by the
   Rust client; use the Python adapter") instead of being interpreted.
4. Transport tests use a local mock server; one `#[ignore]` test calls the live public service and is run by hand.
5. Metrics are not ported (they are Python's in-process registry); the Rust client returns the counts a caller needs.

## Alternatives considered

* **Fall back to Python from Rust.** Rejected: a Rust service must not depend on an interpreter.
* **Extend the core to every JSON cell type.** Deferred until a payload needs it; Coinbase sends numbers.

## Consequences

reqwest and rustls add a large dependency tree (and a C-based crypto provider); the audit in CI covers them.

## Security/risk impact

Outbound requests to one public host, no secrets. A product id is validated against `[A-Z0-9-]` before it reaches a
URL, so nothing else can. Error text carries no URL, header or key.

## Migration/rollback

Nothing calls the client yet except tests. Rollback is deleting the crate.

## Revisit trigger

After this slice: the Rust backfill handler (worker + core + client + the Parquet and coverage writes).

## Slice 2.3 results (2026-11-20)

Built: `crates/agici-coinbase-http` (reqwest 0.13 with rustls; about 230 lines of library) and one more
`agici_native` function. Seven transport tests pass against a local mock server (window requests and exact query
strings; no credential, cookie or auth header sent; a long range as several requests with a repeated bucket as one
bar; 429/404/400/403/503 with `Retry-After`; a timeout and a refused connection as TRANSIENT with no URL in the
message; garbage as PARSE, SCHEMA or UNKNOWN; a bad product or granularity refused with no request). The status
classifier agrees with the adapter's `_raise_for_status` for every status 100-599 across 24 `Retry-After` forms
(including underscores, `inf`, `nan` and exponents); breaking the 404 rule was caught. One read-only call to the
live public service returned 60 one-minute BTC-USD bars with none rejected. Rust tests in the workspace: 50.
Not covered: metrics (Python's), and non-ASCII header values (httpx cannot carry them either).

## Verification sources

`apps/api/src/trading_platform/marketdata/providers/coinbase_exchange.py`, `errors.py`;
`apps/api/tests/unit/marketdata/test_coinbase_exchange.py`.
