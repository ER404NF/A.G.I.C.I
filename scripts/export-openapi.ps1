# M1.11.1's required generation flow, step 1 (backend half): export the
# current OpenAPI schema via the already-built, already-tested
# `trading-platform export-openapi` CLI command (M1.47/M1.48) — this
# script is just a convenience wrapper, no new logic of its own.
#
# The TS-generation half (`pnpm exec openapi-typescript ...` and the
# combined `pnpm api:generate`) remains unbuilt: it needs `apps/web`
# to exist, which it doesn't yet.

param(
    [string]$Output
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $Output) {
    $Output = Join-Path $repoRoot "packages/contracts/openapi.json"
} elseif (-not [System.IO.Path]::IsPathRooted($Output)) {
    # A relative -Output must resolve against the caller's original
    # working directory, not apps/api (where Set-Location below moves
    # to next, an internal detail the caller shouldn't need to know)
    # — found as a real bug by actually running this with a relative
    # path and watching it land in apps/api/packages/... instead.
    $Output = Join-Path (Get-Location) $Output
}

Set-Location (Join-Path $repoRoot "apps/api")
uv run trading-platform export-openapi $Output
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
