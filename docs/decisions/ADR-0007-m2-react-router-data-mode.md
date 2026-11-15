# ADR-0007 --- React Router Data Mode

Status: Accepted

Date: 2026-09-21

## Context

M2 needs real routing: protected/public layouts, redirects that keep a safe return path, lazy route modules and per-group error boundaries. Hand-rolled `window.location` logic would make each of those a bug source.

## Source requirements

`spec/milestones/M02.md` M2.6-M2.9, M2.50, M2.85.

## Decision

Use `react-router` 8.3.1 (pinned exactly; it replaces `react-router-dom`) in Data Mode: one `createBrowserRouter` built once outside React state from the single `QueryClient`. Loaders read the session through TanStack Query and decide: unauthenticated -> `/login?returnTo=<safe path>`, unavailable -> a retryable state on the protected layout (never a login redirect), authenticated -> render. Route path strings live only in `router/routes.ts`; the safe-return-path check is an allowlist (`isSafeInternalReturnPath`).

## Consequences

Loaders re-run on every navigation, so Back onto a protected URL after sign-out fails closed without extra code. Tests render the real route table in a memory router. The router object must be created once (not in a component) so loaders and components share one cache.
