# Drawing hit-test debugging

Use this when selection chooses the wrong object, handles cannot be grabbed, an invisible drawing intercepts input, or drawing gestures interfere with chart pan/pinch.

## Diagnose in order

1. Confirm the object is visible for the active timeframe and price basis and is not globally hidden.
2. Confirm z-order. Hit selection is topmost first; a selected handle has precedence over its body.
3. Confirm the last painted frame was invalidated after pan, zoom, resize or drawing mutation. The coarse bounds and exact hit geometry must come from the current projection.
4. Check pointer kind. Weak magnet and hit tolerances are CSS-pixel contracts; device-pixel scaling must not be applied twice.
5. Check lock separately from hit testing. A locked drawing can be selected but cannot start a drag.
6. For touch, verify only an owned drawing gesture prevents native chart behavior. An unowned pinch/pan must remain available to the chart.

Never fix a miss by making every object capture the pane or by disabling chart gestures. Never allow a hidden/offscreen object into the hit candidates.

## Focused checks

```powershell
Set-Location apps/web
bun run test -- src/features/drawings/drawing-core.test.ts src/features/chart/chart-engine/lwc-drawings-primitive.test.ts src/features/drawings/components/drawing-layer.test.tsx
bunx playwright test e2e/drawing-context-toolbar.spec.ts --project=chromium
```

For performance-sensitive changes, run the opt-in production benchmark exactly as documented by `e2e/drawing-benchmark.spec.ts` and replace the evidence artifact only after a full 10/10 pass.

## Verification fixture

Place two overlapping drawings, select the lower one through the object tree, test body and handle hits, then hide the upper one. Pan/zoom/resize between hits. Verify the selected toolbar tracks the current painted projection and that empty-pane drag/pinch still controls the chart.

## Rollback and escalation

Roll back changes that use a previous frame after invalidation or broaden input ownership beyond an actual hit. Escalate with pointer kind, CSS coordinates, device scale, projected geometry, z-order and the exact object selected; screenshots alone are insufficient.
