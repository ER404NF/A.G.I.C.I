# Install the real installer, use it, update it while the app runs, and uninstall it again.
#
#   packaging\test-installer.ps1 -Setup <AGICI-Setup-x.y.z.exe>
#
# This works on the Windows account that runs it. It is made for the build server and refuses to run
# elsewhere without -OnThisComputer, and always when the app or its data is already there.
# Plain ASCII on purpose (Windows PowerShell 5.1).
param(
    [Parameter(Mandatory = $true)][string]$Setup,
    [switch]$OnThisComputer
)

$ErrorActionPreference = "Stop"
if (-not $env:GITHUB_ACTIONS -and -not $OnThisComputer) {
    throw "this test installs and removes the app on this computer; add -OnThisComputer if you want that"
}
$Setup = (Resolve-Path -LiteralPath $Setup).ProviderPath
$app = Join-Path $env:LOCALAPPDATA "Programs\AGICI"
$data = Join-Path $env:LOCALAPPDATA "AGICI"
$python = Join-Path $app "runtime\python\python.exe"
$shortcut = Join-Path ([Environment]::GetFolderPath("Programs")) "A.G.I.C.I..lnk"
$reset = Join-Path ([Environment]::GetFolderPath("Programs")) "Reset A.G.I.C.I. password.lnk"
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{B7C0B1E4-6E0B-4C57-9B0C-3D1D5D0A6F21}_is1"
foreach ($path in $app, $data, $key) { if (Test-Path -LiteralPath $path) { throw "$path already exists" } }

function Invoke-Setup([string]$what) {
    $log = Join-Path ([System.IO.Path]::GetTempPath()) "agici-setup.log"
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $run = Start-Process -FilePath $Setup -PassThru -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$log`""
    $null = $run.Handle
    if (-not $run.WaitForExit(900000)) { throw "$what did not finish in 15 minutes" }
    if ($run.ExitCode -ne 0) { Get-Content -LiteralPath $log -Tail 60 | Write-Host; throw "$what failed (exit code $($run.ExitCode))" }
    Write-Host ("{0}: {1:N0} s" -f $what, $clock.Elapsed.TotalSeconds)
}

Invoke-Setup "install"
foreach ($path in $python, $shortcut, $reset, $key, "$app\LICENSE", "$app\NOTICE", "$app\licenses\THIRD-PARTY.txt") {
    if (-not (Test-Path -LiteralPath $path)) { throw "missing after the installation: $path" }
}
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
if ($link.TargetPath -ne "$app\runtime\python\pythonw.exe" -or $link.Arguments -ne "-I -m agici_desktop") {
    throw "the shortcut starts '$($link.TargetPath)' '$($link.Arguments)'"
}
if (Test-Path -LiteralPath $data) { throw "the installer must not create $data" }
& "$PSScriptRoot\smoke.ps1" -Root $app

# an update while the app runs, with the data folder a user has
$running = Start-Process -FilePath $python -ArgumentList "-I", "-m", "agici_desktop", "--no-window" -PassThru -WindowStyle Hidden
$null = $running.Handle
$healthy = $false
foreach ($try in 1..300) {
    Start-Sleep -Seconds 1
    if ($running.HasExited) { throw "the installed app stopped by itself (exit code $($running.ExitCode))" }
    try {
        $port = (Get-Content -Raw -LiteralPath "$data\launcher.json" | ConvertFrom-Json).api_port
        $answer = Invoke-RestMethod "http://127.0.0.1:$port/health/ready" -TimeoutSec 5
        if ($answer.status -eq "ok") { $healthy = $true; break }
    } catch { }
}
if (-not $healthy) { throw "the installed app was not healthy after 5 minutes" }
Set-Content -LiteralPath "$app\runtime\left-over.txt" -Value "a file of an older version"
Invoke-Setup "update while the app runs"
if (-not $running.WaitForExit(10000)) { throw "the update did not close the running app" }
if (Test-Path -LiteralPath "$app\runtime\left-over.txt") { throw "the update left an old file behind" }
if (-not (Test-Path -LiteralPath "$data\postgres-data\PG_VERSION")) { throw "the update removed user data" }

# uninstall, silently: the program goes, the data stays
$uninstaller = (Get-ItemProperty -LiteralPath $key).UninstallString.Trim('"')
Start-Process -FilePath $uninstaller -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
foreach ($try in 1..120) {
    if (-not (Test-Path -LiteralPath $app) -and -not (Test-Path -LiteralPath $key)) { break }
    Start-Sleep -Seconds 1
}
foreach ($path in $app, $key, $shortcut, $reset) { if (Test-Path -LiteralPath $path) { throw "still there after uninstalling: $path" } }
if (-not (Test-Path -LiteralPath "$data\postgres-data\PG_VERSION")) { throw "a silent uninstall must keep the user's data" }
Remove-Item -LiteralPath $data -Recurse -Force  # made by this test; checked at the start that it was not there
Write-Host "INSTALLER TEST PASSED"
