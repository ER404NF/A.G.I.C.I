# Indicator performance investigation

Use this when batch calculation, live append, revision recompute, checkpoint storage or chart updates regress. Correctness and point-in-time semantics take priority over a faster but different result.

## Prerequisites

Record the commit, Python/runtime versions, machine, indicator/profile, bar count, dependency class and whether checkpoints were warm or cold. Use deterministic synthetic inputs and keep network/provider latency out of numerical benchmarks.

## Measure

1. Run the local benchmark from the API environment:

```powershell
Set-Location apps\api  # from the repository folder
uv run python ..\..\scripts\bench_indicators.py
```

2. Measure the source-required 2k, 10k, 50k and 250k batch sizes plus live append and revision paths. Record results in `docs/evidence/M06-gate.md`; do not turn one machine's observation into a universal threshold without an ADR.
3. Separate compute time from M4 reads, serialization, WebSocket delivery and chart painting.
4. For a revision, record bars stepped and the checkpoint used. A late revision should do less work than a full recalculation when an intact prior checkpoint exists.
5. Verify the optimization did not change results:

```powershell
# run from the repository folder
uv run --project apps/api pytest apps/api/tests/unit/indicators/test_checkpoints.py apps/api/tests/unit/indicators/test_incremental_and_quality.py -q
```

6. Check checkpoint bounds, cache hit/miss/rejection statistics and memory with multiple instances. A cache is derived state and must remain bounded.

## Recovery and rollback

Roll back an optimization if batch/incremental/revision parity, quality propagation or cache-context validation fails. It is safe to discard derived checkpoints and reseed from canonical bars. Never shorten history, coerce parameters or skip quality work without an explicit product/spec decision.

## Escalate

Escalate with raw measurements, input size, profile, checkpoint state and a reproducible command. If the source needs a numeric service-level target, add an ADR before enforcing it.
