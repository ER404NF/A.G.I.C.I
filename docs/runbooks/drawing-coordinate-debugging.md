# Drawing coordinate debugging

Use this when a drawing moves after pan/zoom, appears at the wrong bar/price, disappears unexpectedly, or a selected toolbar becomes detached from its drawing.

## Invariants to check first

- Persisted anchors contain market coordinates only: nanosecond time, optional logical-bar key, decimal price and pane role. Pixels must never be saved.
- Timestamp is authoritative unless a valid canonical bar key gives a more exact reconstruction.
- The active chart and drawing must have the same price basis.
- A null time/price conversion is not replaced with a guessed coordinate.

## Reproduce

1. Record instrument, timeframe, chart price basis, pane, anchor values and viewport.
2. Select the drawing, then pan, zoom and resize. The drawing, handles and context toolbar must move together.
3. Pan it fully offscreen: the toolbar must hide. Pan it back: it must reappear at the new projection.
4. Deselect and confirm no stale toolbar remains.
5. Repeat across a session gap and, if relevant, with a duplicate-looking display time. Do not compare formatted local-time labels; compare canonical `time_ns`.

## Isolate the layer

- Wrong stored anchor: inspect mapper/API validation and the pointer inverse conversion.
- Correct anchor, wrong x: inspect `drawing-time-axis.ts` and the chart logical/time adapter.
- Correct anchor, wrong y: inspect the attached series `priceToCoordinate`/`coordinateToPrice` and pane role.
- Correct geometry, stale overlay: inspect primitive invalidation on visible-range, size, selection and item changes.
- Hidden only on one chart: inspect scope, timeframe visibility and price-basis filtering before geometry.

## Focused checks

```powershell
Set-Location apps/web
bun run test -- src/features/drawings/drawing-anchor.test.ts src/features/drawings/drawing-time-axis.test.ts src/features/drawings/drawing-projection.test.ts src/features/chart/chart-engine/lwc-drawings-primitive.test.ts
bunx playwright test e2e/drawing-context-toolbar.spec.ts --project=chromium
```

## Recovery and rollback

If projection code is wrong, fix projection/invalidation and keep stored market anchors unchanged. Roll back any code change that writes pixels or silently clamps a null conversion. Escalate with a minimal anchor + viewport fixture if the chart API returns inconsistent conversions.
