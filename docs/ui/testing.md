# Frontend testing

| Layer | Where | Notes |
|---|---|---|
| Unit | `*.test.ts(x)` beside sources | reducer, selectors, safe return path, preferences, contrast |
| Component / route | `router/app-router.test.tsx`, `components/app-shell/app-shell.test.tsx` | real route table via `test/render-with-providers.tsx`; API mocked per URL with `test/mock-api.ts`; viewport via `test/viewport.ts` |
| Static audits | `test/no-web-storage.test.ts` | storage only in `lib/ui-preferences.ts`, one key; no `document.cookie` writes; no direct provider calls |
| Browser E2E | `e2e/*.spec.ts` (Chromium) | need the API + worker + `E2E_OWNER_EMAIL/PASSWORD`; self-skip otherwise |
| Accessibility | `e2e/accessibility.spec.ts` | axe, zero serious/critical |

Run: `pnpm test`, `pnpm test:coverage`, `pnpm test:e2e` (see `apps/web/README.md`).

Visual regression (M2.62/M2.63): `e2e/visual.spec.ts`, opt-in with `VISUAL=1`. Every API
response is mocked (no backend, no live data), so it is deterministic. Baselines are stored
per platform (`e2e/visual.spec.ts-snapshots/*-chromium-win32.png`); they are valid only in
the environment that produced them. Compare: `VISUAL=1 pnpm exec playwright test
e2e/visual.spec.ts`. Update ONLY deliberately, after reviewing the diff:
`VISUAL=1 pnpm exec playwright test e2e/visual.spec.ts --update-snapshots`. CI must
generate and review its own Linux set in its pinned image; never auto-run
`--update-snapshots` in CI. The 36 committed Windows baselines cover login (4 viewports +
invalid/unavailable), Home empty/populated with the sidebar closed/open (4 viewports),
News, Settings, Data Sources, profile menu, AI dialog and long-name overflow.

Populated-Home layout can be viewed in a DEV build with `?fixture=populated` (identity
metadata only; ignored in production builds).


## Instrument-master E2E (M3)

`apps/web/e2e/instruments.spec.ts` runs against the REAL API and a **throwaway** database seeded
with synthetic listing files. It never touches the development database, and it self-skips when the
seed is missing.

```bash
# once: create + migrate + seed the E2E database (from apps/api)
PGPASSWORD=<postgres superuser> psql -U postgres -h 127.0.0.1 -c "CREATE DATABASE trading_platform_e2e OWNER trading_platform"
export POSTGRES_DB=trading_platform_e2e DATA_ROOT=<an empty scratch directory>
uv run alembic upgrade head
uv run python ../../scripts/e2e_seed.py     # refuses unless POSTGRES_DB ends in _e2e

# then run the API against it (same env + SESSION_COOKIE_SECURE=false SESSION_COOKIE_NAME=trading_session_dev)
uv run trading-platform api &
uv run trading-platform worker &            # the self-test job scenario needs it
cd ../web && E2E_OWNER_EMAIL=owner@example.com E2E_OWNER_PASSWORD=devpassword123 npx playwright test
```

Notes: the login rate limiter is in-process, so repeated failed-login runs return 429 until the API
is restarted; the scenarios create a uniquely named watchlist per run, so the E2E database
accumulates lists (drop and re-seed it whenever you like).
