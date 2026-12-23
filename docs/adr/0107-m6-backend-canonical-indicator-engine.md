# ADR-0107 --- M06 backend-canonical indicator engine

Status: Accepted

Date: 2026-12-10

## Context

M6 requires batch, REST and live indicators to agree. Reimplementing formulas in the browser or in separate live code would allow silent numerical drift.

## Decision

The Python backend registry and engine are the canonical implementation of indicator mathematics. REST calculations, incremental updates, checkpoints and live WebSocket state resolve the same registry definitions and execute the same kernels or recursive steppers. The web client consumes values and backend-supplied rendering metadata; it does not calculate financial indicators or infer rendering from indicator names.

## Consequences and trade-offs

- One formula and parameter contract governs historical and live values.
- The browser can render and merge approved updates but cannot silently substitute a local calculation.
- Live operation depends on the application service, while deterministic backend tests can cover all numerical paths.
- A new indicator is incomplete until batch, incremental, revision, quality and rendering contracts agree.

## Verification

- `apps/api/src/trading_platform/indicators/engine.py`
- `apps/api/src/trading_platform/indicators/incremental.py`
- `apps/api/src/trading_platform/indicators/live.py`
- `apps/web/src/features/chart/chart-engine/chart-indicators.ts`
- `apps/api/tests/unit/indicators/test_incremental_and_quality.py`

## Revisit trigger

A second execution runtime is proposed for indicator mathematics or a client must calculate while disconnected.
