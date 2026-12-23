# Indicator gap-quality investigation

Use this when an indicator is marked `TAINTED_INPUT_GAP`, when a known gap is not reflected in quality, or when a value appears to be silently bridged.

## Contract and prerequisites

M6 consumes the actual M4 bar sequence. It never inserts, forward-fills or interpolates bars. Only gaps recorded by M4 taint quality; weekends, holidays and other scheduled closures are not gaps unless M4 recorded one. Quality annotates a number but does not change it.

## Diagnose

1. Confirm M4 contains a gap row overlapping the interval before the flagged bar. Use the market-data gap and coverage commands; do not infer a gap only from wall-clock spacing.

```powershell
Set-Location apps\api  # from the repository folder
uv run trading-platform market-data gaps --instrument <instrument-uuid>
uv run trading-platform market-data coverage --instrument <instrument-uuid>
```

2. Confirm the converted bar sequence remains strictly increasing and contains no fabricated row.
3. Check the dependency horizon:
   - finite windows clear after the gap leaves the lookback;
   - recursive indicators clear after the registry convergence horizon;
   - anchored indicators stay tainted within the affected anchor.
4. Distinguish gap taint from `PROVISIONAL`, `REVISED`, warm-up and unavailable-volume states.
5. Run the focused quality and conversion tests:

```powershell
# run from the repository folder
uv run --project apps/api pytest apps/api/tests/unit/indicators/test_incremental_and_quality.py apps/api/tests/unit/indicators/test_numeric_policy.py -q
```

## Recovery and rollback

Repair the source gap through the M4 gap-repair runbook. Once real provider bars produce a new M4 build, recalculate indicators and invalidate derived checkpoints. Never clear the flag by filling in M6 or by treating a closure as a bar.

## Escalate

Escalate if M4 provenance and the reported quality disagree, or the exchange calendar/source contract cannot decide whether an interval is a gap. Include gap ids, time bounds and build ids without credentials.
