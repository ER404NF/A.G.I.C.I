# ADR-0114 --- M06 session VWAP reset

Status: Accepted

Date: 2026-12-10

## Context

VWAP is cumulative within an anchor. Browser timezone, UTC midnight, exchange sessions and event anchors can produce different answers from identical bars.

## Decision

VWAP receives an explicit anchor id for every bar. Equity session dates come from stored M4 market-calendar rows in the exchange timezone; continuous crypto uses UTC days. Week, month, quarter and year anchors group those session dates. A custom timestamp starts at the first bar at or after the requested instant. Unknown equity sessions fail by name, and browser locale never chooses a reset.

## Consequences and trade-offs

- Historical, REST, checkpoint and live VWAP share the same reset semantics.
- Calendar availability is a hard data dependency for equity VWAP.
- Long fine-grained anchors can exceed interactive bar limits and yield a deliberately reported partial period.
- Event anchors stay unavailable until their upstream event data is reliable.

## Verification

- `apps/api/src/trading_platform/indicators/anchors.py`
- `apps/api/src/trading_platform/indicators/kernels.py`
- `apps/api/tests/unit/indicators/test_vwap_anchors.py`
- `apps/api/tests/integration/test_indicator_routes.py`

## Revisit trigger

Reliable earnings, dividend or split anchors are added, or M4 changes the canonical session-calendar contract.
