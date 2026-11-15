# M1.25.2's dev script - starts the API (M1.5.3), the background worker
# (M1.15.5) and the frontend dev server (M1.12) concurrently, stopping
# all three together when this script exits (Ctrl-C included).
# PostgreSQL is NOT started here: run `scriptsootstrap.ps1` first (or
# start your own PostgreSQL matching .env.example), then create the owner
# once with `uv run trading-platform create-owner`.

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "==> API:      http://127.0.0.1:8000"
$apiProcess = Start-Process -FilePath "uv" `
    -ArgumentList "run", "uvicorn", "trading_platform.main:create_app", "--factory", "--reload" `
    -WorkingDirectory (Join-Path $repoRoot "apps/api") `
    -PassThru -NoNewWindow

Write-Host "==> Worker:   (background jobs)"
$workerProcess = Start-Process -FilePath "uv" `
    -ArgumentList "run", "trading-platform", "worker" `
    -WorkingDirectory (Join-Path $repoRoot "apps/api") `
    -PassThru -NoNewWindow

Write-Host "==> Frontend: http://127.0.0.1:5173"
# `pnpm` is a `.cmd` shim on Windows, not a native executable —
# `Start-Process -FilePath "pnpm"` fails with "%1 is not a valid Win32
# application" (found by actually running this script). Route through
# cmd.exe instead, same as `uv`/other shimmed tools would need if they
# weren't native binaries.
$webProcess = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "pnpm dev" `
    -WorkingDirectory (Join-Path $repoRoot "apps/web") `
    -PassThru -NoNewWindow

try {
    Wait-Process -Id $apiProcess.Id, $workerProcess.Id, $webProcess.Id
} finally {
    Write-Host "Stopping dev servers..."
    # `Stop-Process` does not kill child processes — `pnpm dev`'s cmd.exe
    # wrapper would die but leave the real vite/node process running
    # underneath it (found the hard way earlier this session with stray
    # IPv6-bound vite processes). `taskkill /T` kills the whole tree.
    taskkill /F /T /PID $apiProcess.Id 2>$null
    taskkill /F /T /PID $workerProcess.Id 2>$null
    taskkill /F /T /PID $webProcess.Id 2>$null
}
