# ADR-0023 --- M8 decimal financial values

Status: Accepted

Date: 2026-10-18

## Context

A filed `1.50` is not `1.5000000000000002`, and a sum of binary floats is not the sum a company
reported. Financial figures also vary hugely in size and in the precision the filer chose.

## Source requirements

`spec/milestones/M08.md` M8.17 (numeric precision), M8.18 (XBRL `decimals`), M8.64 (missing values),
M8.106 tests 113-115.

## Decision

1. **PostgreSQL `numeric` without a scale limit, Python `Decimal`.** Raw and normalized values are
   stored exactly as filed. The reported precision is kept (`1.50` round-trips as `1.50`).
2. **Decimal strings at every boundary.** The API sends values as strings (`"95359000000"`), never
   as JSON numbers. The only floats in the system are in the browser, for display formatting
   (`formatValue`); the exact string is always one click away in the provenance dialog.
3. **Parsing is strict.** A value that is not a finite decimal is refused: NaN and Infinity never
   reach a row, a malformed number fails the parse and the artifact is marked FAILED (ADR-0022).
4. **Derived arithmetic uses a fixed decimal context** (28 digits, round-half-even) passed
   explicitly, so a result never depends on a global setting.
5. **Absent is not zero.** A missing, withheld or unavailable value is `null` with a reason, never
   `0` (ADR-0020); the table shows a dash.
6. **`decimals` is not available from this source.** SEC company facts carry no XBRL `decimals`,
   so that column is always empty today; tolerances that would depend on it are parameters
   (`reconciliation.Tolerance`) instead of constants of nature.

## Alternatives considered

* Store `double precision` and round at display. Rejected: sums of filed values drift, and equality
  ("did this restate?") becomes unreliable.
* Store integers in minor units. Rejected: filings mix scales and per-share values.

## Consequences

Values cost more to store and compare than floats. Charting code that needs a number converts
explicitly and says so (`decimalToChartNumber`); fundamentals tables never do arithmetic.

## Security/risk impact

Refusing NaN/Infinity and malformed numbers closes a class of poisoned-payload bugs (M8.106
#113-115).

## Migration/rollback

None. The column type is the migration.

## Revisit trigger

A source that supplies `decimals` (Inline XBRL), or any request to compute on the client.

## Verification sources

`spec/milestones/M08.md` M8.17, M8.18, M8.64, M8.106;
`apps/api/tests/unit/fundamentals/test_sec_foundation.py` (NaN/Infinity/malformed refused),
`apps/api/tests/integration/test_fundamentals_ingest_postgres.py` (exact `1.50` round trip),
`apps/web/src/features/fundamentals/format.test.ts`.
