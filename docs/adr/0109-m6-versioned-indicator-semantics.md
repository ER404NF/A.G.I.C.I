# ADR-0109 --- M06 versioned indicator semantics

Status: Accepted

Date: 2026-12-10

## Context

Indicator names alone do not identify results. Defaults, seeds, zero handling, profiles, sessions and adjustments can all change the produced series.

## Decision

Every calculation carries an engine version, algorithm version and compatibility profile. A canonical specification includes the algorithm version, resolved parameters, source, timeframe, session policy, adjustment mode and profile; its sorted JSON is hashed. Presentation state is excluded. Registry API output carries a checksum of the public registry contract.

Numerical changes require the appropriate algorithm or engine version to change. Checkpoints and cached results are rejected when their versioned calculation context differs.

## Consequences and trade-offs

- Equal specifications are reproducible and shareable; mathematically different requests cannot collide.
- Recolouring or pane movement does not invalidate numerical work.
- Version changes deliberately invalidate derived caches and may require parallel historical results.
- Unsupported profiles fail loudly rather than borrowing another profile's numbers.

## Verification

- `apps/api/src/trading_platform/indicators/versions.py`
- `apps/api/src/trading_platform/indicators/spec.py`
- `apps/api/src/trading_platform/indicators/registry.py`
- `apps/api/src/trading_platform/indicators/checkpoints.py`
- `apps/api/tests/unit/indicators/test_registry_and_engine.py`

## Revisit trigger

A new compatibility profile, a formula semantic change, or a cache scope not represented in the specification.
