# Linux/macOS/WSL convenience (M1.3). Windows users: use the PowerShell
# equivalents in the README's Windows quick start instead.

.PHONY: help api-sync api-test api-lint api-format api-typecheck api-coverage news-load web-install web-dev web-build web-test web-typecheck web-lint web-e2e web-coverage api-generate api-check-drift db-up

help:
	@echo "make api-sync       - uv sync the backend"
	@echo "make api-test       - run backend tests"
	@echo "make api-lint       - ruff check the backend"
	@echo "make api-format     - ruff format the backend"
	@echo "make api-typecheck  - mypy the backend (M1.27)"
	@echo "make api-coverage   - backend test coverage report (M1.26.2 gate: >=85%)"
	@echo "make news-load      - M9 load/soak tests at the spec's sizes (10k-item batch, 100 events in a minute; minutes, needs PostgreSQL)"
	@echo "make web-install    - pnpm install the frontend workspace"
	@echo "make web-dev        - run the frontend dev server"
	@echo "make web-build      - typecheck + production build the frontend"
	@echo "make web-test       - run frontend unit/integration tests"
	@echo "make web-typecheck  - tsc -b the frontend"
	@echo "make web-lint       - eslint the frontend"
	@echo "make web-e2e        - run Playwright E2E tests (needs: pnpm --dir apps/web exec playwright install chromium)"
	@echo "make web-coverage   - frontend test coverage report (M1.26.2 gate: >=80%)"
	@echo "make api-generate   - regenerate the OpenAPI schema + frontend TS types (M1.11.1)"
	@echo "make api-check-drift - fail if the committed contract files are stale (M1.11.2)"
	@echo "make db-up          - start PostgreSQL via Docker Compose"

api-sync:
	# --extra analytics-foundation: a plain `uv sync` uninstalls
	# duckdb/pyarrow/pytz, breaking collection of
	# tests/integration/test_parquet_duckdb_foundation.py (M1.35) —
	# the same footgun already fixed in scripts/check.{sh,ps1} and
	# backend.yml, reproduced and confirmed here too by actually
	# running `uv sync` without the extra and watching it uninstall
	# all three.
	cd apps/api && uv sync --locked --extra analytics-foundation

api-test:
	cd apps/api && uv run pytest -q

api-lint:
	cd apps/api && uv run ruff check .

api-format:
	cd apps/api && uv run ruff format .

api-typecheck:
	cd apps/api && uv run mypy src

api-coverage:
	cd apps/api && uv run pytest --cov=trading_platform --cov-report=term-missing -q

news-load:
	cd apps/api && RUN_LOAD_TESTS=1 uv run pytest tests/integration/test_news_load_postgres.py -q --durations=6

web-install:
	pnpm install --frozen-lockfile

web-dev:
	pnpm --dir apps/web dev

web-build:
	pnpm --dir apps/web build

web-test:
	pnpm --dir apps/web test

web-typecheck:
	pnpm --dir apps/web typecheck

web-lint:
	pnpm --dir apps/web lint

web-e2e:
	pnpm --dir apps/web test:e2e

web-coverage:
	pnpm --dir apps/web test:coverage

api-generate:
	node scripts/api-generate.mjs

api-check-drift:
	node scripts/check-api-contract-drift.mjs

db-up:
	docker compose up -d postgres
