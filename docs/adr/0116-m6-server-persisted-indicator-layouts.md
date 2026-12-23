# ADR-0116 --- M06 server-persisted indicator layouts

Status: Accepted

Date: 2026-12-10

## Context

Indicator selections, parameters, visibility, styles and pane order must survive reloads and follow an authenticated owner. Browser-only state cannot provide authorization or cross-tab conflict handling.

## Decision

Persist layouts and instances in PostgreSQL. Scope every read and mutation to the authenticated owner; another owner's identifier behaves like a missing resource. Every mutation includes `expected_version` and atomically increments the layout version. Parameters are validated by the canonical registry, presentation style is allow-listed, and one active default layout per owner is enforced by the database.

## Consequences and trade-offs

- Layouts survive browser sessions without becoming calculation authority.
- Optimistic conflicts are explicit `409` responses rather than last-write-wins data loss.
- Hiding preserves settings and may suspend live compute; removing deletes the instance.
- PostgreSQL migrations and owner-scoped integration tests are required.

## Verification

- `apps/api/src/trading_platform/indicators/layout_models.py`
- `apps/api/src/trading_platform/indicators/layout_service.py`
- `apps/api/src/trading_platform/api/routes/indicator_layouts.py`
- `apps/api/tests/integration/test_indicator_layouts_postgres.py`

## Revisit trigger

Shared layouts, team ownership, offline conflict resolution or a different persistence model is introduced.
