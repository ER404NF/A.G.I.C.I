# Adding a drawing tool

Use this checklist only after the tool's anchor count, axes, geometry, persistence fields and interactions are source-defined. If any are ambiguous, stop and add a specification/ADR first; do not invent TradingView behavior.

## Implementation checklist

1. Add the type to `apps/api/src/trading_platform/drawings/enums.py` and the matching web literal in `apps/web/src/features/drawings/drawing.types.ts`.
2. Define backend `TOOL_RULES`, allowed geometry options, text policy and failure cases in `validation.py`.
3. Add a new Alembic migration for the database type constraint. Never edit a migration already applied/shared.
4. Add frontend catalog metadata in `drawing-tools.ts`: label, category, anchor/placement count, axes and text support.
5. Reuse the shared reducer. Do not create private click state.
6. Add pure market-to-screen projection, clipping, canvas rendering and exact hit geometry. Persist market anchors, never pixels.
7. Add selection/handle, lock/hide, z-order, visibility, price-basis and accessibility summary behavior.
8. Map API DTOs and strict import/export. Unknown fields/types must remain rejected.
9. Decide snap candidates and provenance explicitly; do not inherit magnet behavior accidentally.
10. Add object-tree and toolbar actions using native accessible controls without taking over chart gestures.

## Required tests

- Backend positive, malformed-anchor/options, authorization/IDOR and optimistic-conflict paths.
- Frontend placement/cancel, projection/clipping, hit/handle precedence, locked/hidden/offscreen, undo/redo, persistence failure and keyboard/touch paths.
- Import rejects an unknown/newer schema and executable-looking content remains inert.
- Visual baselines across the M07 dark/light, 1x/2x and desktop/narrow matrix.
- Production benchmark when the tool changes frame or hit-test cost.

Run the milestone checks from their app directories:

```powershell
Set-Location apps/api
uv run pytest tests/unit/test_drawing_validation.py tests/integration/test_drawings_postgres.py tests/contract/test_drawing_versions.py -q
uv run ruff check .

Set-Location ..\web
bun run typecheck
bun run lint
bun run test
```

## Documentation and release gate

Update the relevant ADR if a decision changes, this runbook if the file map changes, `docs/evidence/M07-gate.md`, and the M07 doctor. Do not mark the tool complete until negative/failure paths and real-browser behavior pass. This work does not authorize LIVE or give AI/risk components execution authority.

## Rollback

Remove the tool through a forward migration and coordinated API/web change. Existing persisted rows require an explicit migration/export plan; never leave them to be reinterpreted as another tool.
