# Adding a built-in indicator

Use this only after the formula and reference semantics are source-defined. An indicator is not complete after one formula: it must satisfy the canonical backend, live, revision, quality, rendering, documentation and version contracts.

## Exact implementation procedure

1. Define the formula and independent reference.
2. Identify the required input schema.
3. Define the parameter schema and defaults.
4. Define warm-up and lookback.
5. Define zero and missing-value behavior.
6. Classify the dependency as finite, recursive or anchored.
7. Implement a slow independent reference.
8. Add a hand-derived golden vector.
9. Implement the batch algorithm.
10. Compare the batch result with the independent reference.
11. Implement incremental state using the same locked semantics.
12. Add a batch/live parity test.
13. Add a revision test.
14. Add a gap-quality test.
15. Register outputs and backend rendering metadata.
16. Add a frontend renderer only if a new plot type is required.
17. Add generated/catalog and operator documentation.
18. Add a TA-Lib or equal-input TradingView comparison when applicable.
19. Benchmark batch, live append and revision behavior.
20. Increment the registry build id by changing the registry contract; bump the algorithm or engine version whenever numerical semantics change.

## Required implementation boundaries

- Add one static registry definition; never load user code, formulas, filesystem modules or dynamic imports.
- Validate all parameters before reading data. Do not coerce strings, swap invalid lengths or substitute volume.
- Keep warm-up/undefined values absent, never zero-filled; reject NaN/infinity.
- Update checkpoint state/fingerprints for recursive or anchored algorithms and prove corrupt/incompatible state is rejected.
- Let the backend declare pane, plots, scale and reference lines. The frontend must not branch on the indicator name.
- Preserve PAPER-only scope. Indicators do not receive broker credentials or execution authority.

## Verification

Run the indicator unit/integration suites, generated-doc freshness check, type/lint checks and the relevant real-browser chart path:

```powershell
# run from the repository folder
uv run --project apps/api pytest apps/api/tests/unit/indicators apps/api/tests/integration/test_indicator_routes.py apps/api/tests/integration/test_indicator_ws.py apps/api/tests/integration/test_indicator_layouts_postgres.py -q
uv run --project apps/api ruff check apps/api/src/trading_platform/indicators apps/api/tests/unit/indicators
uv run --project apps/api mypy apps/api/src/trading_platform/indicators

Set-Location apps\web  # from the repository folder
bun run typecheck
bun run lint
bun run test
```

Update `docs/evidence/M06-gate.md` with the exact tests, reference version and measured performance. The M06 doctor must discover the new registry definition and keep all formula/capability checks passing.

## Rollback and escalation

If the change is unreleased, remove the registry entry and all coordinated code/tests/docs. If persisted layouts or cached specifications already reference it, use a versioned migration/compatibility plan; never reinterpret an old id as another formula. Stop for an ADR/source decision if reference semantics, zero behavior, anchor policy or required inputs are ambiguous.
