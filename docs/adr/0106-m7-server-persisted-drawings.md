# ADR-0106 --- M07 server-persisted drawings

Status: Accepted

Date: 2026-12-06

## Context

Drawings are durable user data shared across sessions, tabs and permitted chart scopes. Browser-only storage cannot provide authorization, recovery or concurrency guarantees.

## Decision

Store drawings in PostgreSQL `chart_drawings` with owner, instrument, optional layout/chart slot, type, scope, market anchors, geometry/style/visibility, price basis, lock/hide, z-order, version and timestamps. Deletes are soft. Reads and every mutation are scoped to the authenticated owner; another user's id is indistinguishable from a missing id. Referenced layouts are ownership-checked on writes.

The server strictly validates tool-specific anchor counts and all structured fields. Scopes are `CHART`, `LAYOUT_SYMBOL` and `GLOBAL_SYMBOL`. List queries compose only the scopes visible to the requested chart context. Autosave uses the authenticated API; WebSocket events announce changes but do not replace server reads.

## Consequences and trade-offs

- The database is the durable source of truth and supports recovery from soft deletion.
- Scope, ownership and instrument identity are enforced server-side rather than trusted from the client.
- PostgreSQL and migrations are required; local history remains intentionally separate and ephemeral.

## Verification

- `apps/api/migrations/versions/a1c3e5f70008_chart_drawings.py`
- `apps/api/src/trading_platform/drawings/models.py`
- `apps/api/src/trading_platform/drawings/service.py`
- `apps/api/tests/integration/test_drawings_postgres.py`

## Revisit trigger

Shared/team ownership, a retention policy for tombstones, or a storage model that replaces relational persistence.
