# Fibonacci parity debugging

Use this when a Fibonacci level differs from a cited TradingView value or when preparing the still-open M07 parity evidence.

## Capture a reproducible reference

Record all of the following from the reference UI: source URL/version/date, symbol and venue, raw or exact adjusted price basis, timeframe, all anchor times and prices, ordered level ratios (including duplicates), reverse setting, chart scale, Fibonacci calculation mode, and displayed precision. A screenshot without those values is not sufficient evidence.

Do not claim project defaults are TradingView defaults. Do not infer undocumented values from pixels. Never paste broker credentials or private account data into the fixture.

## Compare the domain value first

- Linear retracement: `P0 + r * (P1 - P0)` using exact decimal strings.
- Linear three-point extension: `P2 + r * (P1 - P0)` using exact decimal strings.
- Log retracement: positive anchors only; the platform uses log interpolation and rounds to twelve decimals.
- Three-point log extension is intentionally unavailable because M7 has no public parity formula.
- Extension reverse is intentionally unresolved because M7 defines reversal only for two effective endpoints.

Only after the domain price matches should you inspect projection, line placement and label rounding.

## Run focused tests

```powershell
Set-Location apps/web
bun run test -- src/features/drawings/drawing-fib-range.test.ts src/features/drawings/drawing-projection.test.ts src/features/drawings/components/drawing-layer.test.tsx
```

Add cited reference vectors as fixtures without changing the formula merely to match one rounded label. Test ascending/descending anchors, ratios 0 and 1, negative and above-one ratios, custom duplicates, reverse where defined, and display rounding separately.

## Evidence and resolution

Record the reference and observed values in `docs/evidence/M07-gate.md`. A match may close the relevant parity row. An inaccessible or uncitable reference remains OPEN; an unsupported formula remains WARN/OPEN, never a fabricated PASS.

## Rollback and escalation

Roll back any change that replaces exact linear arithmetic with binary floats or silently enables unsupported log/reverse behavior. Escalate with the complete reference tuple and the smallest failing vector.
