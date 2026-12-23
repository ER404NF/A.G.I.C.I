# Drawing WebSocket resynchronization

Use this when two tabs diverge, drawing updates arrive late, or the system WebSocket reconnects and emits `system.resync`.

## Contract

Each browser tab owns one shared authenticated `WS /api/v1/ws/system` connection. A committed drawing mutation publishes `drawing.changed` with `drawing_id`, `instrument_id`, `version` and `operation`; it never sends drawing content. The receiver refetches canonical API data. `system.resync` means the socket may have missed events and requires a full scoped refetch.

## Diagnose

1. Confirm both tabs are signed in as the same owner and display the same instrument/layout/chart slot.
2. In Network, verify one system socket per tab, the correct `Origin`, and the session cookie supplied by the browser. Never copy the cookie into logs.
3. Save one drawing in tab A. Tab B should receive `drawing.changed` and refetch. An event at or below B's held version is correctly ignored.
4. Disconnect/reconnect tab B. After `system.resync`, it must refetch the full list, not patch from remembered events.
5. A DELETE for an unknown local id is ignored; a newer DELETE for a held id removes it and invalidates affected undo entries.

If the mutation succeeded but no event arrived, reload remains safe because PostgreSQL/API are authoritative. Do not retry the mutation to repair notification delivery.

## Focused checks

```powershell
Set-Location apps/web
bun run test -- src/api/shared-system-socket.test.ts src/api/system-socket.test.ts src/features/drawings/drawing-sync.test.ts src/services/drawings.service.test.tsx
bunx playwright test e2e/drawing-sync.spec.ts --project=chromium

Set-Location ..\api
uv run pytest tests/integration/test_drawings_postgres.py -q -k "websocket or event or version"
```

## Recovery and rollback

Reload the affected chart to force an authenticated list query. If reconnect logic regresses, roll back the socket change rather than adding a second socket or accepting drawing content from events. Escalate with event ids/types, versions, timestamps and close codes, excluding cookies and credentials.
