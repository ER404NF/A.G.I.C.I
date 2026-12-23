# ADR-0105 --- M07 magnet snap contract

Status: Accepted

Date: 2026-12-06

## Context

Magnet behavior must be predictable across OHLC and indicator candidates and must not make a stored drawing move when source data is later recalculated.

## Decision

Expose OFF, WEAK and STRONG modes. OFF preserves the free pointer coordinate. WEAK snaps only within 12 CSS pixels for mouse/pen or 18 for touch. STRONG chooses the nearest eligible candidate without that radius. Ties are deterministic in candidate order, with OHLC before indicators. Ctrl/Command inverts enablement for one event only and never changes the saved mode.

Visible overlay indicators publish candidates through a narrow provider interface. A snap stores the chosen canonical price/time plus source provenance; later indicator recalculation does not move the anchor. Snapping never invents a price.

## Consequences and trade-offs

- Geometry remains independent of indicator implementations.
- Strong mode can select a distant candidate by design; the UI must make the active mode visible.
- Provenance is descriptive, not a live dependency on the indicator instance.

## Verification

- `apps/web/src/features/drawings/drawing-snap.ts`
- `apps/web/src/features/drawings/drawing-snap-visibility.test.ts`
- `apps/web/src/features/chart/chart-engine/lwc-drawings-primitive.test.ts`

## Revisit trigger

New snap source types, a different product radius, or a requirement for live-linked anchors.
