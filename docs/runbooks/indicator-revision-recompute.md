# Indicator revision recompute

Use this when a corrected historical bar does not update downstream indicator values, recomputation is unexpectedly large, or a checkpoint is rejected.

## Prerequisites

Capture the instrument, timeframe, session policy, adjustment mode, M4 build id, revised bar timestamp and old/new revision numbers. Confirm it is a newer revision of a known canonical bar; an unknown older bar requires reconciliation.

## Diagnose

1. Identify the dependency class in the registry: finite window, recursive, or cumulative/anchored.
2. Verify a stale or duplicate revision is ignored and a newer revision is classified as `REVISE`, never `APPEND`.
3. Inspect the recompute boundary:
   - finite window: include the dependency lookback;
   - recursive: resume from the newest intact checkpoint before the changed bar, otherwise retained history start;
   - VWAP: recompute the affected anchor suffix;
   - OBV: preserve its cumulative path and profile seed.
4. Confirm checkpoints at or after the revision are discarded. Any checkpoint with a different spec hash, algorithm version, M4 build, session policy or adjustment mode must be refused.
5. Compare the revised incremental result with a fresh batch calculation using exact equality where the checkpointed stepper promises it, otherwise the locked test tolerance.

```powershell
# run from the repository folder
uv run --project apps/api pytest apps/api/tests/unit/indicators/test_incremental_and_quality.py apps/api/tests/unit/indicators/test_checkpoints.py apps/api/tests/unit/indicators/test_recursion_states.py -q
```

## Recovery and rollback

Drop only derived in-memory indicator state and recalculate from canonical M4 bars. Never edit canonical bars, lower a revision, reuse a rejected checkpoint or retry an ambiguous correction as an append. Roll back a planner/checkpoint change if fresh-batch parity cannot be proven.

## Escalate

Escalate when the revised bar is outside retained history, the M4 build cannot be reconciled, or a source contradiction leaves the recompute boundary undefined. Include the sanitized calculation context and checkpoint rejection reason.
