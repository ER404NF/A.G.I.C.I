# Local reproduction of backend.yml's + frontend.yml's mandatory CI
# checks (M1.28.1: "local scripts/check.* must reproduce all mandatory
# CI checks without GitHub" — not just backend.yml's). Windows
# PowerShell — see check.sh for Linux/macOS/WSL.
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

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot

Set-Location (Join-Path $repoRoot "apps/api")

Write-Host "==> uv sync --locked"
# --extra analytics-foundation: without it, a plain `uv sync --locked`
# uninstalls duckdb/pyarrow/pytz, breaking collection of
# tests/integration/test_parquet_duckdb_foundation.py (M1.35) — found
# by actually running this script, not assumed.
uv sync --locked --extra analytics-foundation
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> ruff check"
uv run ruff check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> ruff format --check"
uv run ruff format --check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> mypy"
uv run mypy src
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> pytest"
uv run pytest -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Set-Location (Join-Path $repoRoot "apps/web")

Write-Host "==> pnpm install --frozen-lockfile"
pnpm install --frozen-lockfile
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> pnpm lint"
pnpm lint
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> pnpm typecheck"
pnpm typecheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> pnpm test"
pnpm test
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> pnpm build"
pnpm build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> OpenAPI/TypeScript contract drift (M1.11.2)"
Set-Location $repoRoot
node scripts/check-api-contract-drift.mjs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "All checks passed."
