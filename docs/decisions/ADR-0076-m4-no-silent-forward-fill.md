# ADR-0076 --- M4: a missing bar stays missing; nothing is forward-filled or zero-filled

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

Indicators, charts and later backtests all go wrong quietly if a missing bar is replaced by the previous close or by zero.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'No silent forward-fill'; 'Gaps are first-class records'.

## Decision

1. Gaps are rows (`market_data_gaps`) with a reason and a status; coverage means "asked and answered", not "complete".
2. Aggregation skips partly covered buckets and reports them; a missing value is `null`, never 0.
3. A bar the provider could not supply stays `UNRESOLVABLE`; no bar is invented.

## Alternatives considered

* Forward-fill for a smoother chart: hides data loss.
* Interpolation: invents prices.

## Consequences

Charts show holes as holes; indicators carry whitespace points through them (M6).

## Security/risk impact

None.

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

A strategy that explicitly needs filled data would do it in its own, labeled step.

## Verification sources

`marketdata/aggregation.py`, `marketdata/gaps.py`; the gap and aggregation tests.
