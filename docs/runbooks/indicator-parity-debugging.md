# Indicator parity debugging

Use this when a platform indicator differs from a hand vector, TA-Lib, or an owner-supplied TradingView export. A visible difference is not permission to change `PLATFORM_V1`; first prove both sides used equal inputs and semantics.

## Prerequisites

- Record the indicator id, algorithm/engine version, compatibility profile, parameters, source, timeframe, session policy and adjustment mode.
- Preserve the compared OHLCV rows in increasing time order without credentials or account data.
- Identify the reference library/version and its seed, warm-up, zero and missing-value conventions.

## Diagnose

1. Reproduce with `apps/api/tests/fixtures/indicators/golden_hand_checked.json` or a minimal new fixture.
2. Confirm both sides consume identical bars. Provider/feed, session filtering, adjustment mode and volume must match; never compare visually similar charts with different data.
3. Confirm the platform's resolved specification and `spec_hash`; style and pane state are irrelevant.
4. Compare first-valid indices before comparing values. An early-only difference usually indicates a seed/warm-up convention; a constant offset may indicate OBV's first-bar seed.
5. Run the independent platform checks:

```powershell
# run from the repository folder
uv run --project apps/api pytest apps/api/tests/unit/indicators/test_golden_vectors.py apps/api/tests/unit/indicators/test_numeric_policy.py -q
uv run --project apps/api pytest apps/api/tests/unit/indicators/test_talib_parity.py -q
```

6. For TradingView, export chart data with the candles and indicator column, then compare locally:

```powershell
Set-Location apps\api  # from the repository folder
uv run python ..\..\scripts\compare_tradingview.py 'C:\path\export.csv' --indicator rsi --param length=14 --column RSI
```

7. Classify the result as exact match, tolerance-only display rounding, documented seed/profile difference, unequal inputs, or an unexplained defect. Record the largest error and row, not only a screenshot.

## Recovery and rollback

Fix an implementation only when the frozen formula/profile proves it wrong. Add a failing independent vector first, bump the algorithm or engine version when numbers change, invalidate incompatible checkpoints, and update parity evidence. Roll back any change that merely makes one external sample look closer by silently changing seeds or inputs.

## Escalate

Stop and request a source/ADR decision when public documentation is ambiguous or contradicts the frozen profile. TradingView parity remains unclaimed until an equal-input owner export passes. Never upload proprietary exports or credentials.
