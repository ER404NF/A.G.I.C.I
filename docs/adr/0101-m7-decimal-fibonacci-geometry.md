# ADR-0101 --- M07 decimal Fibonacci geometry

Status: Accepted

Date: 2026-12-06

## Context

Fibonacci ratios and prices are domain values. Binary floating-point arithmetic would make persisted levels and comparisons unstable.

## Decision

Linear retracement and extension formulas use exact decimal strings and the shared exact-decimal operations. A retracement computes `P0 + r * (P1 - P0)`; a three-point extension computes `P2 + r * (P1 - P0)`. Ratios, including negative and greater-than-one values, are stored as ordered list entries so duplicates remain legal. Display rounding never changes the computed value.

Log retracement is explicitly approximate because it requires logarithm/exponential functions, accepts positive prices only and rounds to twelve decimal places. Three-point log extension is not implemented because the source does not define a public parity formula. The shipped ratio sets are project defaults, not claimed TradingView presets.

## Consequences and trade-offs

- Linear results are deterministic across clients and reloads.
- Calculation mode is distinct from the chart scale; `AUTO` resolves to and records the effective mode in snapshots.
- Fibonacci extension reverse remains open because M7 defines endpoint reversal only for the two-anchor case.

## Verification

- `apps/web/src/features/drawings/drawing-fib.ts`
- `apps/web/src/features/drawings/drawing-fib-range.test.ts`
- `apps/web/src/lib/exact-decimal.ts`
- `docs/evidence/M07-gate.md`

## Revisit trigger

A cited TradingView reference vector, a source-defined three-anchor reverse transform, or a documented three-point log formula.
