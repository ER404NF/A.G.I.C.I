# Indicator layout recovery

Use this when indicators disappear after reload, changes conflict across tabs, a layout cannot be loaded, or an instance has invalid parameters/style.

## Contract and prerequisites

PostgreSQL is authoritative for layouts. They are owner-scoped, versioned and independent of instrument; another owner's id returns the same result as a missing id. Every mutation sends `expected_version`. Hiding is not removal, and an empty first layout is valid.

## Diagnose

1. Confirm the user is signed in and `GET /api/v1/chart-indicator-layouts/default` (or the list route) returns the expected owner-scoped layout.
2. Compare the client's held version with the server version. A `409 CHART_LAYOUT_VERSION_CONFLICT` means another accepted mutation won; reload before applying the user's intent again.
3. Check each instance against the current registry. Parameters are calculation state; colour, width, reference lines, visibility and pane order are presentation state.
4. Confirm a hidden instance remains persisted and can be shown with its prior parameters. Confirm a removed instance is absent.
5. For two tabs, reproduce one mutation at a time and verify the losing tab reloads rather than overwriting.
6. Run focused persistence and client queue checks:

```powershell
# run from the repository folder
uv run --project apps/api pytest apps/api/tests/integration/test_indicator_layouts_postgres.py -q
Set-Location apps\web  # from the repository folder
bun run test -- src/services/indicator-layouts.service.test.ts src/features/chart/components/price-chart.test.tsx
```

## Recovery and rollback

Reload the canonical layout, reapply the user's intended mutation with the new version, and let the API validate it. If persistence is unavailable, the chart may retain session-local display state but must say it was not saved. Do not edit rows directly, reuse a stale version, expose another owner's layout, or silently create RSI/MACD defaults.

Roll back a schema/API release only with its forward migration and data compatibility plan. Preserve existing layout rows until their export/migration is explicit.

## Escalate

Escalate repeated conflicts with sanitized layout/instance ids and versions. Any cross-owner visibility is a security incident; stop and follow the incident process.
