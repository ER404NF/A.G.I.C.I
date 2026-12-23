# ADR-0108 --- M06 float64 derived computation

Status: Accepted

Date: 2026-12-10

## Context

Canonical M4 prices and quantities use exact decimal representations, while numerical indicator recurrences and external reference libraries operate on binary floating-point arrays.

## Decision

Convert canonical bar fields explicitly to IEEE-754 float64 at the M4-to-M6 boundary and identify results with `numeric_type = float64`. The conversion never mutates canonical bars. Reject non-finite inputs, preserve missing warm-up values as `None`, and never round intermediate results to display precision.

## Consequences and trade-offs

- Results have a stable, documented numerical type across kernels and APIs.
- Canonical storage remains exact and point-in-time semantics remain in M4.
- Binary representation error is accepted and controlled by tight, indicator-specific parity tolerances.
- NaN and infinity are quarantined instead of propagating into charts or caches.

## Verification

- `apps/api/src/trading_platform/indicators/versions.py`
- `apps/api/src/trading_platform/indicators/bars.py`
- `apps/api/src/trading_platform/indicators/engine.py`
- `apps/api/tests/unit/indicators/test_numeric_policy.py`

## Revisit trigger

A formula requires decimal arithmetic, GPU/vector execution changes arithmetic ordering, or an engine-wide numeric representation changes.
