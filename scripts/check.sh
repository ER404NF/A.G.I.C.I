#!/usr/bin/env bash
# Local reproduction of backend.yml's + frontend.yml's mandatory CI
# checks (M1.28.1: "local scripts/check.* must reproduce all mandatory
# CI checks without GitHub" — not just backend.yml's). Linux/macOS/WSL
# — see check.ps1 for Windows.
#
# Deliberately mirrors only the checks that can run without a live
# PostgreSQL (backend: lint/format/typecheck/unit+contract tests;
# frontend: lint/typecheck/Vitest/build) — the same scope this
# development environment itself has been limited to all along (no
# Docker here). `integration.yml`'s checks (real PostgreSQL,
# migrations, Playwright E2E against a running stack) remain unbuilt
# and out of scope here for the same reason. Once PostgreSQL-dependent
# integration tests exist (M1.7.4/M1.8), add a migration/DB step here
# matching backend.yml's steps 9-10.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$REPO_ROOT/apps/api"

echo "==> uv sync --locked"
# --extra analytics-foundation: without it, a plain `uv sync --locked`
# uninstalls duckdb/pyarrow/pytz, breaking collection of
# tests/integration/test_parquet_duckdb_foundation.py (M1.35) — found
# by actually running this script, not assumed.
uv sync --locked --extra analytics-foundation

echo "==> ruff check"
uv run ruff check .

echo "==> ruff format --check"
uv run ruff format --check .

echo "==> mypy"
uv run mypy src/trading_platform
# The launcher runs only on Windows, so it is checked with the Windows types.
uv run mypy --platform win32 src/agici_desktop

echo "==> pytest"
uv run pytest -q

cd "$REPO_ROOT/apps/web"

echo "==> pnpm install --frozen-lockfile"
pnpm install --frozen-lockfile

echo "==> pnpm lint"
pnpm lint

echo "==> pnpm typecheck"
pnpm typecheck

echo "==> pnpm test"
pnpm test

echo "==> pnpm build"
pnpm build

echo "==> OpenAPI/TypeScript contract drift (M1.11.2)"
cd "$REPO_ROOT"
node scripts/check-api-contract-drift.mjs

echo "All checks passed."
