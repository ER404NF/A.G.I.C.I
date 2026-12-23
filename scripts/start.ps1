# For developers: set up and run the app from the source folder on Windows (double-click Start.cmd).
# Users install the app instead (packaging\README.md).
#
# The first run installs what is missing (after asking), creates a PRIVATE database inside this
# folder (postgres-data\, port 54329), creates your sign-in and loads the instrument list. Later
# runs only start the app. A computer that already has its own .env keeps using its own database.
#
# Plain ASCII on purpose: Windows PowerShell 5.1 misreads other characters in a script file.
param(
    [switch]$SetupOnly,  # set up, do not start
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$api = Join-Path $root "apps\api"
$dbPort = 54329
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Say([string]$text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }

function Invoke-Checked([string]$what, [scriptblock]$action) {
    & $action
    if ($LASTEXITCODE -ne 0) { throw "$what failed. Read the lines above, or send them for help." }
}

function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
        [Environment]::GetEnvironmentVariable("Path", "User")
}

function Find-PostgresBin {
    $onPath = Get-Command initdb.exe -ErrorAction SilentlyContinue
    if ($onPath) { return (Split-Path -Parent $onPath.Source) }
    $roots = @($env:ProgramFiles) + (Get-PSDrive -PSProvider FileSystem | ForEach-Object { $_.Root })
    foreach ($base in $roots) {
        $found = Get-ChildItem -Path (Join-Path $base "PostgreSQL\*\bin\initdb.exe") `
            -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
        if ($found) { return $found.DirectoryName }
    }
    return $null
}

function Get-MissingTools {
    $missing = @()
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        $missing += @{ Name = "uv (runs the Python part)"; Id = "astral-sh.uv" }
    }
    $node = Get-Command node -ErrorAction SilentlyContinue
    if (-not $node -or -not ((& node --version) -match "^v24\.")) {
        $missing += @{ Name = "Node.js 24"; Id = "OpenJS.NodeJS.24" }
    }
    if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) {
        $missing += @{ Name = "pnpm"; Id = "pnpm.pnpm" }
    }
    if (-not (Find-PostgresBin)) {
        $missing += @{ Name = "PostgreSQL 18 (the database)"; Id = "PostgreSQL.PostgreSQL.18" }
    }
    return , $missing
}

# -- 1. tools ----------------------------------------------------------------------------------
Say "Checking the tools"
$missing = Get-MissingTools
if ($missing.Count -gt 0) {
    Write-Host "These are needed and not installed:"
    $missing | ForEach-Object { Write-Host "  - $($_.Name)" }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is not available. Install 'App Installer' from the Microsoft Store, then retry."
    }
    $answer = Read-Host "Install them now with winget? (y/n)"
    if ($answer -ne "y") { throw "Nothing was installed." }
    foreach ($tool in $missing) {
        winget install --id $tool.Id -e --accept-package-agreements --accept-source-agreements
    }
    Update-Path
    $still = Get-MissingTools
    if ($still.Count -gt 0) {
        $names = ($still | ForEach-Object { $_.Name }) -join ", "
        throw "Still missing: $names. Close this window, open it again, and retry."
    }
}
$pg = Find-PostgresBin

# -- 2. settings and secrets -------------------------------------------------------------------
$envFile = Join-Path $root ".env"
if (-not (Test-Path -LiteralPath $envFile)) {
    Say "Creating your settings file (.env)"
    $text = [System.IO.File]::ReadAllText((Join-Path $root ".env.example"))
    $text = $text -replace "(?m)^POSTGRES_PORT=.*?(?=\r?$)", "POSTGRES_PORT=$dbPort"
    [System.IO.File]::WriteAllText($envFile, $text, $utf8)
}
$secret = Join-Path $root "secrets\postgres_password"
if (-not (Test-Path -LiteralPath $secret)) {
    New-Item -ItemType Directory -Force (Split-Path -Parent $secret) | Out-Null
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $password = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    [System.IO.File]::WriteAllText($secret, $password, $utf8)
}

# -- 3. database -------------------------------------------------------------------------------
# Only the private database is managed here: a different port in .env means you run your own.
$ownDatabase = [bool](Select-String -LiteralPath $envFile -Pattern "^POSTGRES_PORT=$dbPort\s*$" -Quiet)
$dataDir = Join-Path $root "postgres-data"
$startedDatabase = $false
$env:PGPASSWORD = [System.IO.File]::ReadAllText($secret).Trim()
if ($ownDatabase) {
    if (-not (Test-Path -LiteralPath (Join-Path $dataDir "PG_VERSION"))) {
        Say "Creating the database (first run only)"
        Invoke-Checked "Creating the database" {
            & "$pg\initdb.exe" -D $dataDir -U trading_platform --pwfile=$secret `
                --auth=scram-sha-256 -E UTF8 --locale=C
        }
    }
    & "$pg\pg_ctl.exe" -D $dataDir status | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Say "Starting the database"
        $log = Join-Path $dataDir "server.log"
        # Start-Process, not a pipeline: the server keeps the pipe open and would hang the script.
        $start = Start-Process -FilePath "$pg\pg_ctl.exe" -NoNewWindow -PassThru -ArgumentList @(
            "-D", "`"$dataDir`"", "-l", "`"$log`"", "-o", "`"-p $dbPort -h 127.0.0.1`"", "-w", "start")
        $null = $start.Handle
        $start.WaitForExit()
        if ($start.ExitCode -ne 0) { throw "The database did not start. See $log" }
        $startedDatabase = $true
    }
    $exists = & "$pg\psql.exe" -h 127.0.0.1 -p $dbPort -U trading_platform -d postgres -tAc `
        "select 1 from pg_database where datname='trading_platform'"
    if ($exists -ne "1") {
        Invoke-Checked "Creating the database" {
            & "$pg\createdb.exe" -h 127.0.0.1 -p $dbPort -U trading_platform trading_platform
        }
    }
}

$processes = @()
try {
    # -- 4. the app ----------------------------------------------------------------------------
    Say "Installing the app's packages (the first run takes several minutes)"
    Invoke-Checked "Installing the Python packages" {
        uv sync --locked --extra analytics-foundation --directory $api
    }
    Invoke-Checked "Installing the web packages" { pnpm --dir $root install --frozen-lockfile }
    Invoke-Checked "Preparing the database tables" { uv run --directory $api alembic upgrade head }

    function Get-Count([string]$sql) {
        $port = ((Select-String -LiteralPath $envFile -Pattern "^POSTGRES_PORT=(\d+)").Matches[0].Groups[1].Value)
        return [int](& "$pg\psql.exe" -h 127.0.0.1 -p $port -U trading_platform -d trading_platform -tAc $sql)
    }

    if ((Get-Count "select count(*) from users where is_owner") -eq 0) {
        Say "Creating your sign-in (the password is not shown while you type)"
        $email = Read-Host "Your email address"
        Invoke-Checked "Creating your sign-in" {
            uv run --directory $api trading-platform create-owner --email $email
        }
    }
    if ((Get-Count "select count(*) from instruments where instrument_type <> 'FX_SPOT_PAIR'") -eq 0) {
        Say "Loading the list of instruments (a few minutes, needs the internet)"
        $listLog = Join-Path $root "data\instrument-list.log"
        uv run --directory $api trading-platform instrument-master refresh --all | Out-File -Encoding utf8 $listLog
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Some lists were skipped (the US SEC list needs your email in .env, see the setup check)."
            Write-Host "Details: $listLog"
        }
    }
    if ($SetupOnly) { Say "Setup finished."; return }

    # -- 5. start ------------------------------------------------------------------------------
    Say "Starting. Keep this window open; close it to stop the app."
    $processes += Start-Process uv -PassThru -NoNewWindow -WorkingDirectory $api -ArgumentList `
        "run", "trading-platform", "api", "--port", "8000"
    $processes += Start-Process uv -PassThru -NoNewWindow -WorkingDirectory $api -ArgumentList `
        "run", "trading-platform", "worker"
    $worker = @("bin\agici-worker.exe", "target\release\agici-worker.exe") |
        ForEach-Object { Join-Path $root $_ } | Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
    if ($worker) {
        $processes += Start-Process $worker -PassThru -NoNewWindow -WorkingDirectory $root
    } else {
        Write-Warning "The history worker is missing: crypto price history will not load."
    }
    $processes += Start-Process cmd.exe -PassThru -NoNewWindow `
        -WorkingDirectory (Join-Path $root "apps\web") -ArgumentList "/c", "pnpm dev"

    # say it is ready only when the server really answers, database included
    $ready = $false
    foreach ($try in 1..60) {
        Start-Sleep -Seconds 1
        try {
            $health = Invoke-RestMethod "http://127.0.0.1:8000/health/ready" -TimeoutSec 3
            if ($health.status -eq "ok") { $ready = $true; break }
        } catch { }
    }
    if (-not $ready) { Write-Warning "The server is not healthy yet. Send the lines above for help." }
    Write-Host ""
    Write-Host "The app is at http://127.0.0.1:5173"
    if (-not $NoBrowser) { Start-Process "http://127.0.0.1:5173" }
    Wait-Process -Id ($processes | ForEach-Object { $_.Id })
} finally {
    $ErrorActionPreference = "Continue"
    foreach ($process in $processes) { taskkill /F /T /PID $process.Id 2>$null | Out-Null }
    if ($startedDatabase -and -not $SetupOnly) { & "$pg\pg_ctl.exe" -D $dataDir stop -m fast | Out-Null }
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
