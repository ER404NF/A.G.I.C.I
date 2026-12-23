# Drawing version conflict

Use this when the UI says `This drawing was changed elsewhere. It was reloaded.` or the API returns HTTP 409 `DRAWING_VERSION_CONFLICT`.

## What the conflict means

Every drawing mutation carries `expected_version`. The server locks the owner-scoped row, refuses a stale version and reports `details.current_version`. A conflict is a safety result, not a transient error to retry blindly.

## Resolution

1. Stop editing that drawing and preserve the intended change outside the app if it is complex.
2. Let the client refetch, or reload the chart. The server copy is authoritative.
3. Compare the reloaded geometry/style/text with the intended change.
4. Reapply the user intent once against the new version. If it conflicts again, find the other active tab/device or automation before another attempt.

Do not copy the old request and replace only `expected_version`; doing so can overwrite the change that caused the conflict. Never update the database version directly.

## Diagnose repeated conflicts

- In browser Network, inspect the failed PATCH/DELETE/reorder and confirm it contains the version that was actually displayed.
- Confirm `GET /api/v1/drawings/{drawing_id}` returns a newer version for the same signed-in owner.
- Inspect the system WebSocket for `drawing.changed`; it carries ids/version/operation only, and the client must refetch the object.
- A change event at or below the held version is an echo and should be ignored. A newer event invalidates local undo entries for that drawing.

## Verify the contract

```powershell
Set-Location apps/api
uv run pytest tests/integration/test_drawings_postgres.py -q -k "version or conflict"

Set-Location ..\web
bun run test -- src/services/drawings.service.test.tsx src/features/drawings/drawing-sync.test.ts
```

The expected outcome is one 409 for a stale mutation, no lost newer data, a refetch, and no blind retry.

## Escalation

Escalate if the freshly refetched version conflicts without another writer, or if a successful mutation increments by anything other than one. Include drawing id, old/current versions, operation and timestamps; exclude credentials and cookie values.
