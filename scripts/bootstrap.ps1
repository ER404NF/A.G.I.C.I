# M1.25.1 (Windows / PowerShell) bootstrap - the scripted form of steps
# 2-4 and 7's dependency install:
#
#   2. create the PostgreSQL secret file (never overwrites an existing one)
#   3. start PostgreSQL via Docker Compose (skipped with -SkipDocker, or
#      when Docker isn't installed - a locally installed PostgreSQL that
#      matches .env.example's POSTGRES_* settings works equally well)
#   4. backend deps (`uv sync --locked`) + `alembic upgrade head`
#   7. frontend deps (`pnpm install --frozen-lockfile`)
#
# `create-owner` is deliberately NOT run here: it prompts for a password
# without echo (M1.8.3) and must be typed by a person. The closing hint
# tells you the exact command.
#
# POSTGRES_PASSWORD_FILE (the same variable Settings reads) overrides where
# the secret lives; default is .\secrets\postgres_password.
#
# -DryRun prints every step instead of running it (touches nothing).

param(
    [switch]$SkipDocker,
    [switch]$SkipWeb,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot

function Invoke-Step {
    param([string]$Display, [scriptblock]$Action)
    Write-Host "  `$ $Display"
    if (-not $DryRun) {
        & $Action
        if ($LASTEXITCODE -ne 0) { throw "step failed (exit $LASTEXITCODE): $Display" }
    }
}

$secretFile = if ($env:POSTGRES_PASSWORD_FILE) { $env:POSTGRES_PASSWORD_FILE } `
    else { Join-Path $repoRoot "secrets\postgres_password" }

Write-Host "==> 1/4 PostgreSQL secret file: $secretFile"
if (Test-Path -LiteralPath $secretFile) {
    Write-Host "  exists - left untouched"
} else {
    Write-Host "  creating a random 32-byte URL-safe password"
    if (-not $DryRun) {
        New-Item -ItemType Directory -Force (Split-Path -Parent $secretFile) | Out-Null
        $bytes = New-Object byte[] 32
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $password = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
        # No trailing newline, no BOM: Settings strips whitespace, but a
        # BOM would corrupt the first character.
        [System.IO.File]::WriteAllText($secretFile, $password, (New-Object System.Text.UTF8Encoding($false)))
    }
}

Write-Host "==> 2/4 Database"
if ($SkipDocker) {
    Write-Host "  -SkipDocker: expecting PostgreSQL to already be running (see .env.example)"
} elseif (Get-Command docker -ErrorAction SilentlyContinue) {
    Invoke-Step "docker compose up -d postgres" {
        docker compose -f (Join-Path $repoRoot "compose.yaml") up -d postgres
    }
} else {
    Write-Host "  Docker not found - expecting a locally installed PostgreSQL (see .env.example)"
}

Write-Host "==> 3/4 Backend"
$apiDir = Join-Path $repoRoot "apps\api"
Invoke-Step "uv sync --locked --extra analytics-foundation" {
    uv sync --locked --extra analytics-foundation --directory $apiDir
}
Invoke-Step "uv run alembic upgrade head" {
    uv run --directory $apiDir alembic upgrade head
}

if ($SkipWeb) {
    Write-Host "==> 4/4 Frontend: skipped (-SkipWeb)"
} else {
    Write-Host "==> 4/4 Frontend"
    # `pnpm` may be a .cmd shim on Windows; PowerShell resolves that natively.
    Invoke-Step "pnpm install --frozen-lockfile" {
        pnpm --dir $repoRoot install --frozen-lockfile
    }
}

Write-Host ""
Write-Host "Bootstrap complete. Next:"
Write-Host "  cd apps\api; uv run trading-platform create-owner --email you@example.com"
Write-Host "  scripts\dev.ps1        # API + worker + frontend"
