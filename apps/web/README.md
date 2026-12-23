# A.G.I.C.I. web interface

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

- `src/router/`: routes (the only place with route strings), loaders, layouts.
- `src/pages/`: one directory per page. `setup/` is the first start and the password reset.
- `src/features/`: chart, news, events, fundamentals, setup and the dev-only diagnostics.
- `src/services/`: TanStack Query hooks, one file per part of the API.
- `src/api/`: the typed HTTP client, the generated schema and the WebSocket clients. `fetch` is
  allowed only here.
- `src/styles/`: the design tokens and the themes. The default theme is Paper.
- `e2e/`: Playwright specs.

## In the installed desktop app

The API serves the production build itself, on this computer only. Then:

- `/setup#token=...` creates the sign-in, `/setup#reset=...` sets a new password. The launcher makes
  the one-time token; the page removes it from the address bar at once.
- `GET /setup/keys` says `desktop: true`. The setup check then has key forms and "Restart now". In a development checkout it shows the instructions instead.
- The Content-Security-Policy allows one outside address: GitHub's latest-release API, asked only
  when the user presses "Check for updates" on the About page.
- `/dev/*` pages are not in the production build.

## End-to-end tests

`pnpm test:e2e` runs Playwright (Chromium). The unauthenticated-redirect
scenario needs no backend. The other scenarios (login, `/auth/me`, cookie
attributes, self-test job, logout, back navigation) need the API and the
worker running with the development cookie settings, plus an owner:

```bash
# in apps/api (PostgreSQL migrated, owner created with create-owner)
SESSION_COOKIE_NAME=trading_session_dev SESSION_COOKIE_SECURE=false uv run trading-platform api &
uv run trading-platform worker &

# in apps/web
E2E_OWNER_EMAIL=you@example.com E2E_OWNER_PASSWORD=... pnpm test:e2e
```

Without `E2E_OWNER_EMAIL`/`E2E_OWNER_PASSWORD` those specs skip. Set `E2E_BASE_URL` to run the
suite against a server that is already running, for example one with its own test database.
