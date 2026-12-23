# ADR-0102 --- M07 optimistic drawing versioning

Status: Accepted

Date: 2026-12-06

## Context

Drawings can be edited from multiple tabs or devices. A late mutation must not overwrite a newer server copy.

## Decision

Every persisted drawing starts at version 1. Update, delete, reorder and batch-update operations require the caller's expected version, lock the owned row, compare versions and increment exactly once on success. A mismatch returns the current version as an HTTP 409 conflict; it is never retried blindly.

The web client may show an optimistic change, but the server copy is authoritative. On failure or conflict it refetches/rolls back and invalidates local undo entries that depend on the stale object. WebSocket notifications trigger scoped refetches rather than applying unvalidated payloads as state.

## Consequences and trade-offs

- Concurrent writes fail visibly instead of silently losing data.
- The version is part of every mutating client flow and undo/redo must use the version returned by the server.
- Conflict resolution is refetch-and-reapply by user intent; no automatic field merge is claimed.

## Verification

- `apps/api/src/trading_platform/drawings/service.py`
- `apps/api/src/trading_platform/api/routes/drawings.py`
- `apps/api/tests/integration/test_drawings_postgres.py`
- `apps/web/src/services/drawings.service.ts`

## Revisit trigger

A collaborative merge model, offline write queue, or server-side event log that replaces row versions.
