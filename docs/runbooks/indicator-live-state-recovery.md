# Indicator live-state recovery

Use this when historical indicator values render but stop updating, a chart says an instance is not updating live, or the indicator socket requests a resynchronization.

## Contract and prerequisites

Indicators share the one authenticated market-data WebSocket. The backend is authoritative: `indicator_update` carries a newest point, `indicator_invalidate` tells the browser to refetch from a boundary, and `indicator_resync` requires a fresh calculation. WebSocket events never replace persisted bars or layouts.

Confirm the user is signed in, the REST calculation succeeds, canonical bars are current, and the chart has at least one visible indicator. Do not copy session cookies into logs.

## Diagnose

1. In browser Network tools, verify exactly one `/api/v1/ws/market-data` connection for the tab and a successful `indicator_subscription_ack` for each visible instance.
2. If the ack rejects an instance, record its id and reason, then compare its parameters with `GET /api/v1/indicators/registry/{id}`. Do not coerce or drop parameters.
3. Confirm new canonical bars are arriving. No source bar means no indicator update; this is not an indicator repair.
4. Interpret messages:
   - `indicator_update`: merge only a newer point or a newer revision of the newest point.
   - `indicator_invalidate`: refetch the stored calculation from the supplied boundary.
   - `indicator_resync`: discard live merge assumptions and refetch the full requested calculation.
5. On reconnect, confirm the browser resubscribes and the old connection released its state.
6. Run focused checks:

```powershell
# run from the repository folder
uv run --project apps/api pytest apps/api/tests/unit/indicators/test_live_hub.py apps/api/tests/integration/test_indicator_ws.py -q
Set-Location apps\web  # from the repository folder
bun run test -- src/api/market-socket-indicators.test.ts src/features/chart/components/use-live-indicators.test.tsx src/features/chart/chart-engine/indicator-live.test.ts
```

## Recovery and rollback

Reload the chart to force a REST calculation and a clean subscription. Restarting the API intentionally drops its in-memory derived state; clients must receive/recreate state through resubscription, never through hand-edited checkpoints. If a release broke reconnect or merge logic, roll back that release rather than opening a second socket or accepting out-of-order values.

## Escalate

Escalate with sanitized socket message types, chart/instance ids, calculation revisions, bar timestamps/revisions and close codes. If the bar is unknown to retained state, reconciliation/refetch is required; never fabricate the missing history.
