# ADR-0098 --- M07 market-coordinate drawing model

Status: Accepted

Date: 2026-12-06

## Context

M7.2-M7.4 require drawings to survive pan, zoom, resize, data reloads and chart-canvas recreation. Pixel coordinates cannot provide that durability.

## Decision

Persist anchors in market coordinates: UTC nanosecond time, optional logical-bar key, exact decimal price and pane role. Time or price may be absent only for tools that do not use that axis. The canonical timestamp remains authoritative unless a valid bar key gives a more exact reconstruction. Pixel points exist only while projecting, painting, hit testing or handling a pointer.

Exports carry separate schema and geometry versions. A geometry meaning change requires a migration and a version bump; it must never silently reinterpret stored anchors.

## Consequences and trade-offs

- Pan, zoom and resize reproject the same semantic drawing.
- Nanosecond time and decimal prices stay strings at serialization boundaries, avoiding JavaScript precision loss.
- Projection may return no coordinate. Callers must keep the interaction pending or hide/cull the drawing rather than invent a point.
- Reconstructing a drawing requires the chart time/price adapters and the relevant pane.

## Verification

- `apps/web/src/features/drawings/drawing.types.ts`
- `apps/web/src/features/drawings/drawing-export.ts`
- `apps/web/src/features/drawings/drawing-time-axis.test.ts`
- `apps/api/tests/contract/test_drawing_versions.py`

## Revisit trigger

A new anchor kind, a changed geometry interpretation, or a pane model that cannot be identified by `pane_role`.
