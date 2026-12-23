# ADR-0111 --- M06 Bollinger population standard deviation

Status: Accepted

Date: 2026-12-10

## Context

Bollinger Bands implementations differ on sample versus population variance and on whether deviation is calculated from raw source values or a smoothed basis.

## Decision

`PLATFORM_V1` calculates deviation over the raw source window using population standard deviation (`ddof = 0`). Bands are `basis +/- multiplier * deviation`; the chosen moving-average basis does not replace the raw deviation window. Variance uses a stable two-pass calculation and cannot be emitted as a negative value from cancellation.

## Consequences and trade-offs

- The formula is explicit and matches the accepted TA-Lib comparison for the covered profile.
- A sample-standard-deviation implementation is intentionally incompatible and needs another profile/version.
- Large-price/small-spread fixtures guard against cancellation regressions.

## Verification

- `apps/api/src/trading_platform/indicators/kernels.py`
- `apps/api/tests/unit/indicators/test_numeric_policy.py`
- `apps/api/tests/unit/indicators/test_talib_parity.py`
- `apps/api/tests/fixtures/indicators/golden_hand_checked.json`

## Revisit trigger

A supported compatibility profile requires different deviation semantics.
