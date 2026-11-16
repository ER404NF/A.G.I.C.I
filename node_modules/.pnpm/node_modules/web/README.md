# Trading Platform — frontend

React 19 + Vite 8 + TypeScript 5.9 SPA (M1.12). See the root
[`README.md`](../../README.md) and
[`docs/PROGRESS.md`](../../docs/PROGRESS.md) for overall project
status.

## Commands

```bash
pnpm dev          # dev server, http://127.0.0.1:5173
pnpm build        # typecheck (tsc -b) + production build
pnpm typecheck    # tsc -b only
pnpm test         # Vitest unit/integration tests
pnpm test:watch   # Vitest in watch mode
pnpm test:e2e     # Playwright E2E (needs Chromium: `pnpm exec playwright install chromium`)
pnpm lint         # ESLint
```

Or via the root `package.json` scripts: `pnpm dev:web`,
`pnpm build:web`, `pnpm typecheck:web`, `pnpm test:web`,
`pnpm test:e2e:web`, `pnpm lint:web`.

## Regenerating the API contract

```bash
pnpm api:generate   # from the repo root — exports the backend's
                     # OpenAPI schema and regenerates src/api/schema.d.ts
```

`src/api/schema.d.ts` is a generated file (header:
`// GENERATED FILE — DO NOT EDIT MANUALLY`) — never hand-edit it.

## Structure

- `src/app/` — `App`, routing, providers, the top-level error boundary.
- `src/api/` — the typed HTTP client (M1.13), the generated OpenAPI
  schema, and the WebSocket client (M1.14).
- `src/auth/` — local auth state, TanStack Query hooks, the
  authenticated-route guard.
- `src/features/` — page-level components, one directory per feature.
- `e2e/` — Playwright specs.

## What's real today

Everything in the UI talks to the real backend: `POST /api/v1/auth/login`
(login page), `GET /api/v1/auth/me` (session check / route guard),
`POST /api/v1/auth/logout` (Sign out on `/app`), and on the dev-only
`/dev/system` page `GET /api/v1/system/info` plus the self-test job panel
(`POST /api/v1/jobs/self-test`, polled via `GET /api/v1/jobs/{id}`).
`src/api/websocket.ts` (`SystemSocket`) is implemented and unit-tested but
no page mounts it yet.

## End-to-end tests

`pnpm test:e2e` runs Playwright (Chromium). The unauthenticated-redirect
scenario needs no backend. The other scenarios (login, `/auth/me`, cookie
attributes, self-test job, logout, back navigation) need the API and the
worker running with the development cookie settings, plus an owner:

```bash
# in apps/api (PostgreSQL migrated, owner created with create-owner)
SESSION_COOKIE_NAME=trading_session_dev SESSION_COOKIE_SECURE=false   uv run trading-platform api &
uv run trading-platform worker &

# in apps/web
E2E_OWNER_EMAIL=you@example.com E2E_OWNER_PASSWORD=... pnpm test:e2e
```

Without `E2E_OWNER_EMAIL`/`E2E_OWNER_PASSWORD` those specs skip.
