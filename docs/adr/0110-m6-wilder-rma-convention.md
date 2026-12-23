# ADR-0110 --- M06 Wilder RMA convention

Status: Accepted

Date: 2026-12-10

## Context

RMA, SMMA and Wilder smoothing are often presented as different indicators even though their intended recurrence is the same. Seed choices can still make implementations disagree for many bars.

## Decision

`PLATFORM_V1` has one RMA implementation: seed with the arithmetic mean of the first `n` values, then update with `(previous * (n - 1) + current) / n`. SMMA, Wilder MA and Wilder smoothing are aliases, not separate kernels. RSI, ATR and DMI/ADX use explicit Wilder-compatible recursive state and their own documented first-valid indices.

## Consequences and trade-offs

- Aliases cannot drift into numerically different implementations.
- Seed behavior and warm-up are testable parts of the algorithm version.
- Other libraries may differ early because they choose a different seed; that difference is reported rather than hidden.

## Verification

- `apps/api/src/trading_platform/indicators/kernels.py`
- `apps/api/src/trading_platform/indicators/recursion.py`
- `apps/api/src/trading_platform/indicators/registry.py`
- `apps/api/tests/unit/indicators/test_kernels.py`
- `apps/api/tests/unit/indicators/test_talib_parity.py`

## Revisit trigger

An external compatibility profile requires a different seed or recurrence.
