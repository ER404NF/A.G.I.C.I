# ADR-0104 --- M07 raw and adjusted drawing price basis

Status: Accepted

Date: 2026-12-06

## Context

A price coordinate only has meaning relative to the raw or adjusted series on which it was created. Silently projecting an adjusted drawing over a raw chart changes its market meaning.

## Decision

Persist a drawing `price_basis` as `RAW` or `ADJUSTED:<PROFILE>`. The M5 chart currently displays RAW prices. A drawing whose basis does not equal the active chart basis is hidden from projection and interaction and is listed with an explanatory badge. It is never converted or reinterpreted automatically.

Exports include one price basis and only drawings with that basis. Imports and API writes validate the field. A future adjusted chart must name its exact profile and only render matching drawings unless a separately specified, auditable conversion is introduced.

## Consequences and trade-offs

- Corporate-action adjustments cannot silently move annotations.
- Users may see a drawing in the object manager but not on the active chart.
- Supporting a new adjustment profile requires explicit series identity and migration/conversion policy.

## Verification

- `apps/api/src/trading_platform/drawings/validation.py`
- `apps/web/src/features/drawings/drawing-visibility.ts`
- `apps/web/src/features/drawings/drawing-export.ts`
- `apps/web/src/features/drawings/components/drawing-layer.test.tsx`

## Revisit trigger

The chart gains adjusted-price modes or a source defines a safe conversion between price bases.
