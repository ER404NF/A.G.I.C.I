# ADR-0098 --- M7: no reverse on the three-point extension; no TradingView comparison

Status: Accepted. Owner decisions, 2026-12-13.

## Context

M7.35 defines `reverse` as swapping two effective endpoints. The extension tool has three anchors and the source
defines no reverse for it (M7 gate row 63). Three further rows (55, 67, 40) ask for comparisons with TradingView
output that only the owner could capture, and no value may be invented (M7.31, M7.42).

## Decision

1. The three-point Fibonacci extension has **no reverse option**. The server refuses `reverse: true` for it and drops
   the `reverse: false` that earlier builds stored. The retracement keeps `reverse` unchanged.
2. The platform is a separate application, not a companion or clone of TradingView. The owner **waives** the
   TradingView comparison rows (55, 67, 40). No compatibility or parity claim may be made anywhere; the level sets
   stay labelled as project defaults.

## Consequences

M7 rows 55, 67 and 40 are EXCLUDED by owner decision, not PASS. A later wish to claim parity reopens them.
The M6 TradingView row is not covered by this record.
