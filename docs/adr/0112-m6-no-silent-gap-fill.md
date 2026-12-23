# ADR-0112 --- M06 no silent gap fill

Status: Accepted

Date: 2026-12-10

## Context

Fabricating missing bars changes windows, recurrences and volume-weighted values. Treating market closures as data gaps would also mislabel valid series.

## Decision

M6 consumes the actual ordered M4 bars and never inserts, forward-fills or interpolates a missing bar. Only gaps recorded by M4 taint indicator quality. Scheduled closures are not gaps unless M4 records one. Numerical values are still calculated over the supplied bars; a separate quality state reports when a dependency window includes a known gap.

## Consequences and trade-offs

- Indicator time semantics remain faithful to canonical source data.
- Consumers can distinguish a value calculated across missing source data without losing the value itself.
- Finite, recursive and cumulative indicators require different taint horizons.
- Repairs belong in M4 provenance-aware workflows, not in indicator formulas.

## Verification

- `apps/api/src/trading_platform/indicators/bars.py`
- `apps/api/src/trading_platform/indicators/quality.py`
- `apps/api/tests/unit/indicators/test_incremental_and_quality.py`

## Revisit trigger

M4 introduces a provenance-preserving synthetic-bar contract explicitly consumable by M6.
