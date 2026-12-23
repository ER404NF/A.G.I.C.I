# ADR-0113 --- M06 recursive revision recompute

Status: Accepted

Date: 2026-12-10

## Context

Revising an old input can change every later value of a recursive indicator. Recomputing only the revised point produces a plausible but false series; recomputing all retained history is correct but unnecessarily expensive.

## Decision

Treat a newer version of a known bar as a revision, never an append. Invalidate checkpoints at or after the changed bar and resume from the newest intact, context-matching checkpoint before it; if none exists, recompute from the retained beginning. Finite indicators include their dependency lookback, anchored indicators restart at the affected anchor, and unknown older bars require reconciliation. Stale revisions are ignored.

## Consequences and trade-offs

- Incremental and fresh batch results remain identical after revisions.
- Checkpoint fingerprints and calculation context prevent corrupt or incompatible state reuse.
- A change before the newest checkpoint may still require substantial recomputation.
- The WebSocket sends an invalidation boundary instead of flooding one update per affected point.

## Verification

- `apps/api/src/trading_platform/indicators/incremental.py`
- `apps/api/src/trading_platform/indicators/checkpoints.py`
- `apps/api/src/trading_platform/indicators/live.py`
- `apps/api/tests/unit/indicators/test_checkpoints.py`
- `apps/api/tests/unit/indicators/test_live_hub.py`

## Revisit trigger

Persistent distributed checkpoints, a different retention model, or a correction protocol that supplies replacement history ranges.
