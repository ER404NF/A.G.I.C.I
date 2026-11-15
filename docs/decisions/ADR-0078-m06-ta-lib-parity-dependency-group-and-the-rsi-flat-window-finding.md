# ADR-0078 --- M06: a development-only TA-Lib oracle, and what it found about the RSI flat window

Status: Accepted (foundation closeout, item 06-01)

Date: 2026-11-03

## Context

M6.143-M6.152 name TA-Lib as the external reference for indicator parity. The kernels had only hand-derived
vectors (independent of the code but small) and independently written reference implementations, because
NumPy and TA-Lib were not installed. Running TA-Lib shows where the kernels truly agree with it and where a
convention differs.

## Source requirements

`spec/milestones/M06.md` M6.33 (RSI zero edge), M6.143-M6.152 (validation vectors, tolerances, profiles).

## Decision

1. A dependency group `parity = [numpy, ta-lib]` in `apps/api/pyproject.toml`, listed in
   `[tool.uv] default-groups` so a plain `uv sync` installs it and the tests run everywhere instead of
   skipping. It is development-only: nothing in `src/` imports it. The lock gained one package (`ta-lib`
   0.8.3); NumPy 2.5.4 was already locked and no existing package changed version.
2. The parity tests state per indicator whether the match is exact (RSI, Bollinger, ATR, Stochastic, ROC, SMA,
   EMA, WMA, OBV under `TALIB_0_7_1`) or a same-formula-different-seed convergence (MACD, +DI, -DI, ADX), with
   the horizon after which they agree to 1e-9; the early difference is asserted too, so a change of seeding
   cannot go unnoticed.
3. **RSI of an all-flat window.** M6.33 says TA-Lib returns 0 and that PLATFORM_V1's lock of 0 "matches current
   TA-Lib". TA-Lib 0.8.3 returns 50. The platform keeps 0, because the specification locks the platform's
   value, and the divergence is a tested, written fact rather than a claim of a match.

## Alternatives considered

* Pin TA-Lib 0.7.1 to keep the spec's statement true: an old release for one edge case, and it would not
  represent what a user installing TA-Lib today sees.
* Change PLATFORM_V1 to 50: contradicts the lock in M6.33, and 0 vs 50 for a flat window is a product decision,
  not a bug to fix silently. Revisit if the owner wants TA-Lib's current value (a new compatibility profile).

## Consequences

CI installs a binary wheel for TA-Lib (manylinux wheels exist for 0.6+); if one is missing on a runner the
tests skip rather than fail (`importorskip`). TradingView parity (item 75) remains open: no citable values.

## Security/risk impact

A development-only dependency with a bundled C library; not shipped in the application image
(`apps/api/Dockerfile` uses `--no-dev` and does not install the group).

## Migration/rollback

Delete the group and the test file; no application code depends on it.

## Revisit trigger

A TA-Lib release that changes any compared value; a decision to add a TA-Lib-current compatibility profile.

## Verification sources

`tests/unit/indicators/test_talib_parity.py` run on 2026-11-03; TA-Lib 0.8.3 and NumPy 2.5.4 from the lock.
