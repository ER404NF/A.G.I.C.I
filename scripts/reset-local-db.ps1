# Explicit, confirmation-gated local database reset (M1.24.3):
# "Database reset requires an explicit script; ordinary `docker compose
# down` should not delete data. Destructive command must require
# visible confirmation unless invoked with explicit --yes in CI/test
# environment." This script is that explicit script — the raw
# `docker compose down -v` steps documented in
# docs/runbooks/database-reset.md are for someone who already knows
# exactly what they're doing; this wraps them with a guard so an
# accidental run can't silently wipe local data.
#
# Only .ps1 is reserved for this script (spec/milestones/M01.md's M1.3
# tree lists `reset-local-db.ps1`, no `.sh` counterpart) — this
# environment is Windows, so that's what's built.

param(
    # Skip the interactive confirmation prompt. For CI/automated test
    # environments only (M1.24.3's own carve-out) — never pass this
    # against a database with data you care about.
    [switch]$Yes
)

$ErrorActionPreference = "Stop"

Write-Host "This will PERMANENTLY DELETE all data in the local 'postgres_data' Docker volume and re-apply every migration from scratch." -ForegroundColor Yellow

if (-not $Yes) {
    $confirmation = Read-Host "Type 'reset' to continue, anything else to abort"
    if ($confirmation -ne "reset") {
        Write-Host "Aborted. No changes made." -ForegroundColor Cyan
        exit 1
    }
}

$repoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "==> docker compose down -v (stopping Postgres and deleting its data volume)"
docker compose --project-directory $repoRoot down -v
if ($LASTEXITCODE -ne 0) { throw "docker compose down -v failed (exit $LASTEXITCODE)" }

Write-Host "==> docker compose up -d postgres (starting a fresh, empty container)"
docker compose --project-directory $repoRoot up -d postgres
if ($LASTEXITCODE -ne 0) { throw "docker compose up -d postgres failed (exit $LASTEXITCODE)" }

Write-Host "==> alembic upgrade head (re-applying every migration from scratch)"
Push-Location (Join-Path $repoRoot "apps/api")
try {
    uv run alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "alembic upgrade head failed (exit $LASTEXITCODE)" }
} finally {
    Pop-Location
}

Write-Host "Local database reset complete." -ForegroundColor Green
