# ADR-0099 --- M07 Lightweight Charts series primitives

Status: Accepted

Date: 2026-12-06

## Context

M7.0 and M7.4 require project-owned drawings without forking Lightweight Charts 5.2. The chart already owns time and price projection and must remain authoritative during viewport changes.

## Decision

Render drawings with one project-owned `ISeriesPrimitive` attached to the price series. Each paint projects stored market anchors through the chart time scale and series price scale, clips to the current pane, records the painted screen-space frame for hit testing, and paints on the primitive top layer. `updateAllViews`, drawing changes and selection changes invalidate stale hit data and request a repaint.

The chart controller is the only runtime integration point with Lightweight Charts. Geometry, canvas painting and hit testing remain project modules with pure inputs where practical.

## Consequences and trade-offs

- The chart library continues to own pan, zoom, resize and high-DPI canvas lifecycle.
- Hit testing uses the same projected frame that was painted; before a fresh paint it recomputes from current chart state rather than using stale coordinates.
- Drawings are included in attributed screenshot export by requesting the top layer; the transient crosshair is excluded.
- This depends on the pinned Lightweight Charts 5.2 primitive and coordinate APIs.

## Verification

- `apps/web/src/features/chart/chart-engine/lwc-drawings-primitive.ts`
- `apps/web/src/features/chart/chart-engine/lwc-drawings-primitive.test.ts`
- `apps/web/src/features/drawings/drawing-canvas.ts`
- `apps/web/e2e/drawing-context-toolbar.spec.ts`

## Revisit trigger

A Lightweight Charts major-version upgrade, a multi-pane primitive requirement, or a renderer that cannot use the series projection.
