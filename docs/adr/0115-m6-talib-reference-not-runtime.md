# ADR-0115 --- M06 TA-Lib reference, not runtime

Status: Accepted

Date: 2026-12-10

## Context

TA-Lib is valuable as an independent numerical oracle, but making it the production engine would obscure platform-specific conventions and couple runtime availability to a native dependency.

## Decision

Keep TA-Lib and NumPy in the development-only parity dependency group. Production calculations use the versioned platform kernels. Parity tests compare equal inputs and record exact matches, convergence after seed differences, and intentional profile differences. A mismatch is evidence to investigate, not permission to change `PLATFORM_V1` silently.

## Consequences and trade-offs

- Production remains independent of TA-Lib installation and ABI details.
- External comparisons can detect formula regressions without defining every platform convention.
- Known differences, including flat RSI and early recursive seeds, remain visible in evidence.
- TradingView claims still require an equal-input reference export; TA-Lib cannot stand in for it.

## Verification

- `apps/api/tests/unit/indicators/test_talib_parity.py`
- `apps/api/pyproject.toml`
- `uv.lock`
- `docs/evidence/M06-gate.md`

## Revisit trigger

TA-Lib becomes an approved production dependency or a new compatibility profile promises TA-Lib semantics beyond the currently supported cases.
