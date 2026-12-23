# Start the built or installed app like a user would, but without a window, and prove that it works:
#
#   packaging\smoke.ps1 -Root <program folder> [-Data <empty folder>]
#
# PATH holds only Windows itself, so nothing can come from an installed Python, Node.js or PostgreSQL.
# It checks only the app itself, never a data provider: an outage there must not fail a release.
# The app gets its own data folder and picks free ports: a copy that is already running is not touched.
# Plain ASCII on purpose (Windows PowerShell 5.1).
param(
    [Parameter(Mandatory = $true)][string]$Root,
    [string]$Data,
    [int]$TimeoutSeconds = 300,
    [switch]$KeepData
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Root = (Resolve-Path -LiteralPath $Root).ProviderPath.TrimEnd("\")
if (-not $Data) { $Data = Join-Path ([System.IO.Path]::GetTempPath()) ("agici-smoke-" + [guid]::NewGuid().ToString("N")) }
if (Test-Path -LiteralPath $Data) {
    if (Get-ChildItem -LiteralPath $Data -Force) { throw "$Data is not empty" }
}
New-Item -ItemType Directory -Force $Data | Out-Null
$logs = Join-Path ([System.IO.Path]::GetTempPath()) ("agici-smoke-logs-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $logs | Out-Null
$python = Join-Path $Root "runtime\python\python.exe"

# PostgreSQL is started by the folder's short name (AGICI~1) when the real one has unusual letters.
$places = @("$Root\", "$((New-Object -ComObject Scripting.FileSystemObject).GetFolder($Root).ShortPath)\")
# Without a short name it goes through links in a folder that the app makes for this and removes again.
$linkFolders = @()

function Get-AppProcesses {
    foreach ($name in @(Get-Content -LiteralPath (Join-Path $Data "links.txt") -ErrorAction SilentlyContinue)) {
        $folder = Join-Path $env:ProgramData $name
        if ($name -match "^agici-[0-9a-f]{32}$" -and $script:linkFolders -notcontains $folder) {
            $script:linkFolders += $folder
            $script:places += "$folder\"
        }
    }
    Get-CimInstance Win32_Process | Where-Object {
        $path = $_.ExecutablePath
        $path -and ($places | Where-Object { $path.IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    }
}

function Get-Listing { (Get-ChildItem -LiteralPath $Root -Recurse -Force | ForEach-Object { "$($_.FullName)|$($_.LastWriteTimeUtc.Ticks)" }) }

function Get-Page([string]$url) { Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 15 }

function Start-App([int]$round) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    Remove-Item -LiteralPath (Join-Path $Data "launcher.json") -ErrorAction SilentlyContinue
    $app = Start-Process -FilePath $python -ArgumentList "-I", "-m", "agici_desktop", "--no-window" -PassThru `
        -WorkingDirectory $env:SystemRoot -WindowStyle Hidden `
        -RedirectStandardOutput "$logs\out$round.txt" -RedirectStandardError "$logs\err$round.txt"
    $null = $app.Handle  # keeps the exit code readable
    while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
        Start-Sleep -Milliseconds 500
        if ($app.HasExited) { throw "the app stopped by itself (exit code $($app.ExitCode))" }
        try {
            $ports = Get-Content -Raw -LiteralPath (Join-Path $Data "launcher.json") | ConvertFrom-Json
            $answer = Get-Page "http://127.0.0.1:$($ports.api_port)/health/ready"
            if ($answer.StatusCode -eq 200 -and ($answer.Content | ConvertFrom-Json).status -eq "ok") {
                Write-Host ("start {0}: healthy after {1:N0} s on port {2}" -f $round, $clock.Elapsed.TotalSeconds, $ports.api_port)
                return @{ Process = $app; Url = "http://127.0.0.1:$($ports.api_port)" }
            }
        } catch { }
    }
    throw "the app was not healthy after $TimeoutSeconds seconds"
}

function Stop-App($running) {
    & $python -I -m agici_desktop --quit
    if ($LASTEXITCODE -ne 0) { throw "--quit failed (exit code $LASTEXITCODE)" }
    if (-not $running.Process.WaitForExit(60000)) { throw "the app did not stop within a minute after --quit" }
    if ($running.Process.ExitCode -ne 0) { throw "the app ended with exit code $($running.Process.ExitCode)" }
    foreach ($try in 1..20) {
        $left = @(Get-AppProcesses)
        if ($left.Count -eq 0) {
            foreach ($folder in $linkFolders) { if (Test-Path -LiteralPath $folder) { throw "links left behind: $folder" } }
            Write-Host "stopped, no process left$(if ($linkFolders) { ', links removed' })"
            return
        }
        Start-Sleep -Milliseconds 500
    }
    throw "still running after --quit: $(($left | ForEach-Object { $_.Name }) -join ', ')"
}

$saved = @{}
Get-ChildItem Env: | Where-Object { $_.Name -match "^(PATH|PYTHON.*|AGICI_.*|PG.*|POSTGRES_.*|APP_.*|VIRTUAL_ENV)$" } |
    ForEach-Object { $saved[$_.Name] = $_.Value }
$ok = $false
try {
    foreach ($name in $saved.Keys) { Remove-Item -LiteralPath "Env:$name" }
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:AGICI_DATA = $Data
    if (@(Get-AppProcesses).Count) { throw "a copy from $Root is already running" }
    $before = Get-Listing

    $running = Start-App 1
    $page = Get-Page "$($running.Url)/"
    if ($page.Content -notmatch 'id="root"') { throw "the start page is not the app" }
    $asset = [regex]::Match($page.Content, 'src="(/assets/[^"]+\.js)"').Groups[1].Value
    if (-not $asset -or (Get-Page "$($running.Url)$asset").Headers["Content-Type"] -notmatch "javascript") {
        throw "the app's script is not served"
    }
    if ((Get-Page "$($running.Url)/setup").Content -notmatch 'id="root"') { throw "/setup does not open the app" }
    $first = (Get-Page "$($running.Url)/api/v1/setup/first-run").Content
    if ($first -notmatch '"desktop":\s*true' -or $first -notmatch '"owner_required":\s*true') {
        throw "unexpected first-run answer: $first"
    }
    $names = @(Get-AppProcesses | ForEach-Object { $_.Name } | Sort-Object -Unique)
    Write-Host "running: $($names -join ', ')"
    foreach ($name in "postgres.exe", "python.exe") {
        if ($names -notcontains $name) { throw "$name is not running" }
    }
    Write-Host "page, script and first-run answer are right"
    Stop-App $running

    $running = Start-App 2  # the second start uses the existing database
    Stop-App $running

    $changed = Compare-Object $before (Get-Listing)
    if ($changed) { throw "the program folder was changed: $(($changed | Select-Object -First 5 | ForEach-Object { $_.InputObject }) -join '; ')" }
    Write-Host "the program folder was not changed"
    $ok = $true
    Write-Host "SMOKE TEST PASSED: $Root"
} finally {
    if (-not $ok) {
        # the reasons, for the build log; then stop what this test started
        Get-ChildItem -LiteralPath $logs, (Join-Path $Data "logs") -File -ErrorAction SilentlyContinue | ForEach-Object {
            Write-Host "--- $($_.Name)"; Get-Content -LiteralPath $_.FullName -Tail 40 | Write-Host
        }
        Get-AppProcesses | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    }
    foreach ($name in "PATH", "AGICI_DATA") { Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue }
    foreach ($name in $saved.Keys) { Set-Item -LiteralPath "Env:$name" -Value $saved[$name] }
    Remove-Item -LiteralPath $logs -Recurse -Force -ErrorAction SilentlyContinue
    if (-not $KeepData) { Remove-Item -LiteralPath $Data -Recurse -Force -ErrorAction SilentlyContinue }
}
