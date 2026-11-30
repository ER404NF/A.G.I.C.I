# ADR-0092 --- Rust migration, phase 2, slice 2: the Coinbase candles core

Status: Proposed. The owner chose this slice on 2026-11-20 (after ADR-0091). It authorizes the pure core only;
the HTTP transport and the backfill handler are later slices.

Date: 2026-11-20

## Context

`marketdata/providers/coinbase_exchange.py` fetches public candles. Its logic splits into a transport (httpx, status
classification, metrics) and a core that needs no network: planning windows of at most 300 candles, building the
query strings, reading `[time, low, high, open, close, volume]` rows, and mapping them to canonical bars under the
rules of M4.22, M4.35, M4.39 and M4.139. The core is where the correctness rules live and where recorded payloads
can pin behavior exactly; the transport is replaceable. A Rust backfill handler (the end goal of phase 2) needs this
core first.

## Source requirements

`spec/milestones/M04.md` M4.22-M4.23 (300-candle windows; an absent bucket is never filled), M4.35 (no float between
the provider's digits and the stored value), M4.39 (a bar breaking its OHLC invariants is rejected and counted,
never clamped), M4.86, M4.139; ADR-0090 (partial port, steps aside); ADR-0091.

## Decision

1. A pure crate `agici-coinbase` (no network, no Python types): `plan_chunks`, `candle_query`, and `map_bars`, which
   takes the window parameters, the clock reading and the response bodies and returns the canonical bars plus the
   count of rejected candles.
2. **Partial by design, as in ADR-0090.** The JSON reader accepts exactly an array of arrays whose cells are JSON
   numbers; anything else (a string or null cell, a malformed body, a number that overflows) returns "not mine" and
   the Python adapter decides, including every error classification. Inside the grammar the result must equal
   Python's: the same bars, the same rejected count, the same digits.
3. **Exact digits.** Numbers stay as the text the provider sent; comparisons for the OHLC invariants are decimal
   comparisons on that text, never a float.
4. The differential test runs the real Python adapter against an `httpx` mock on generated payloads (valid, boundary
   repeats, out-of-window rows, OHLC violations, negative and non-integer times, long ranges over several windows)
   and compares every bar field and the rejected count; the query strings are compared with the adapter's own.
5. No change to the Python adapter or to any default. The core is reachable from Python as `agici_native` functions
   for the tests only.

## Alternatives considered

* **Port the transport too.** Deferred: it adds reqwest, TLS and error classification, none of which can be
  checked against recorded payloads; it follows once the core is proven.
* **Parse with serde_json.** Rejected for the core: it would force `arbitrary_precision` on the whole workspace
  (the job payloads share the crate) or turn digits into floats.

## Consequences

A third place knows the Coinbase column order and the rejection rules until the Python adapter is retired; the
differential test is what keeps them in step.

## Security/risk impact

No network, no credentials, no secrets. Public market data only. Nothing can enable LIVE or touch an order.

## Migration/rollback

Nothing calls the crate except tests. Rollback is deleting `crates/agici-coinbase` and its binding.

## Revisit trigger

After the differential test passes and the owner picks the next slice (the transport, then the backfill handler).

## Slice 2.2 results (2026-11-20)

Built: `crates/agici-coinbase` (about 400 lines with 5 unit tests) and two `agici_native` functions
(`coinbase_plan`, `coinbase_map_bars`). The differential test runs the real adapter behind an httpx mock against
3,000 generated requests (all six timeframes, one to 650 candles so up to three windows, decimals with exponents,
OHLC and volume violations, fractional, exponent and negative times, out-of-window and repeated rows): 0 differences
in bars, rejected counts and query strings; Rust answered every case, because the generator stays inside the grammar.
Dropping the negative-volume rejection from the Rust was caught. Not covered: the transport, HTTP status
classification and the metrics, which stay in Python; and the garbage-body cases, which the unit tests check only
as "Rust steps aside".

## Verification sources

`apps/api/src/trading_platform/marketdata/providers/coinbase_exchange.py`, `chunking.py`, `settlement.py`,
`models.py` (`MarketBar`); `apps/api/tests/unit/marketdata/test_coinbase_exchange.py`.
