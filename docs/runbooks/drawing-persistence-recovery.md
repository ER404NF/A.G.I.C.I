# Drawing persistence recovery

Use this when drawings disappear after a reload, an instrument/layout switch, a failed save or an accidental delete.

## Prerequisites

- Work only in PAPER/research mode; this procedure never enables LIVE.
- Identify the signed-in owner, instrument, layout and chart slot.
- Preserve any drawing JSON export and a database backup before changing data.
- Start the stack as described in [`local-start.md`](local-start.md) and confirm `GET /health/ready` is healthy.

## Diagnose before recovering

1. Open the drawing object tree. A drawing can be present but hidden, timeframe-filtered, locked, on another scope, or made on an incompatible price basis.
2. Reload the same instrument/layout/slot. The list request is `GET /api/v1/drawings?instrument_id=...&layout_id=...&chart_slot_id=...`; a different context intentionally returns a different scope union.
3. In browser developer tools, distinguish:
   - 401/403: session or CSRF problem; follow [`lost-session.md`](lost-session.md).
   - 409 `DRAWING_VERSION_CONFLICT`: follow [`drawing-version-conflict.md`](drawing-version-conflict.md).
   - 422 `VALIDATION_ERROR`: preserve the response and the submitted JSON; do not weaken validation.
   - 5xx or failed readiness: repair the database/API before retrying.
4. With a database backup available, inspect without mutating:

```sql
SELECT drawing_id, owner_user_id, instrument_id, scope, layout_id,
       chart_slot_id, drawing_type, price_basis, version, updated_at, deleted_at
FROM chart_drawings
ORDER BY updated_at DESC;
```

An active row has `deleted_at IS NULL`. The API deliberately hides tombstones and drawings owned by another user.

## Recover

- If the drawing is only hidden or filtered, correct the visibility/scope through the object tree. Do not edit its anchors.
- If a valid drawing export exists, import it into the matching instrument and price basis. Import creates validated server objects with new ids; verify them before deleting any surviving originals.
- If the row is a tombstone and no export exists, stop and escalate. M07 has soft deletion but no public undelete endpoint. Do **not** clear `deleted_at` manually: that bypasses versioning, authorization, validation and WebSocket notification.
- If rows are absent because the database was restored or reset, restore the database backup using [`database-reset.md`](database-reset.md), then run migrations and recheck the owner/instrument context.

## Verify

- Reload two browser tabs on the same context and confirm the recovered objects appear in both.
- Move one recovered drawing and confirm one version increment and one update in the other tab.
- Run the persistence and IDOR regression tests:

```powershell
Set-Location apps/api
uv run pytest tests/integration/test_drawings_postgres.py -q
```

## Rollback and escalation

An imported recovery is rolled back by deleting only the newly created ids through the app. Escalate with the owner/instrument/layout/slot, drawing ids, API error code and backup timestamp; never include session cookies, CSRF values or database passwords.
