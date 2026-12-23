# Build the exact installed program folder of the Windows app into -Stage.
#
#   packaging\build.ps1 -PostgresDir "C:\Program Files\PostgreSQL\18"   # use an installed PostgreSQL 18
#   packaging\build.ps1                                                 # download the pinned one (389 MB)
#
# Only files git would keep are used, from a clean copy: no .env, no secrets, no local data.
# Needs: git, uv, Node.js 24, pnpm, and Visual Studio or its Build Tools (for the C++ runtime files).
# Plain ASCII on purpose (Windows PowerShell 5.1 misreads other characters in a script file).
param(
    [string]$Stage,
    [string]$PostgresDir,
    [switch]$UpdateLicenses  # also refresh licenses\THIRD-PARTY.txt in the project
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# -- pinned versions -------------------------------------------------------------------------------
$pythonVersion = "3.13.16"  # python-build-standalone build, fetched and checked by uv
$postgresVersion = "18.7"
# Page: https://www.enterprisedb.com/download-postgresql-binaries . The hash is the one EnterpriseDB
# publishes next to the file (same address plus ".sha256"). Change both lines together.
$postgresUrl = "https://get.enterprisedb.com/postgresql/postgresql-18.7-4-windows-x64-binaries.zip"
$postgresSha256 = "c9bf7cec5fc3943bd89a3212db22d23394b1b14fa021432395bd1cbd05e77347"

$root = Split-Path -Parent $PSScriptRoot
if (-not $Stage) { $Stage = Join-Path $root "dist\stage" }
$Stage = [System.IO.Path]::GetFullPath($Stage)
# A folder that names nobody: some tools write the folder they worked in into their output.
$work = Join-Path $env:PUBLIC "agici-build"
$source = Join-Path $work "src"

function Say([string]$text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }

function Invoke-Checked([string]$what, [scriptblock]$action) {
    & $action
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" }
}

function Reset-Folder([string]$path) {
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force }
    New-Item -ItemType Directory -Force $path | Out-Null
}

# Copy with robocopy: it handles long paths, and /XD, /XF leave things out by name.
function Copy-Tree([string]$from, [string]$to, [string[]]$options = @()) {
    robocopy $from $to /E /NFL /NDL /NJH /NJS /NP /R:2 /W:1 @options | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "copying $from failed (robocopy $LASTEXITCODE)" }
    $global:LASTEXITCODE = 0
}

function Remove-Parts([string]$base, [string[]]$parts) {
    foreach ($part in $parts) {
        Get-Item -Path (Join-Path $base $part) -Force -ErrorAction SilentlyContinue |
            Remove-Item -Recurse -Force
    }
}

# Only an empty folder or an earlier stage is replaced, never something else by mistake.
if ((Test-Path -LiteralPath $Stage) -and (Get-ChildItem -LiteralPath $Stage -Force | Select-Object -First 1) -and
    -not (Test-Path -LiteralPath (Join-Path $Stage "runtime\python\python.exe"))) {
    throw "$Stage is not empty and is not an earlier stage. Choose another folder."
}

$saved = @{}
foreach ($name in "CI", "VIRTUAL_ENV") {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name)
}
Push-Location $root
try {
    # -- 1. clean copy ---------------------------------------------------------------------------
    Say "Copying the project files"
    Reset-Folder $source
    $files = Invoke-Checked "listing the project files" {
        git -c core.quotepath=off ls-files --cached --others --exclude-standard
    }
    $files = $files | Where-Object {
        $_ -match "^(apps|config|packages|packaging)/" -or $_ -notmatch "/"
    }
    $private = $files | Where-Object { $_ -match "(^|/)\.env($|\.(?!example$))" -or $_ -match "(^|/)secrets/" }
    if ($private) { throw "refusing to package private files: $($private -join ', ')" }
    foreach ($file in $files) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { continue }  # deleted, not committed
        $target = Join-Path $source $file
        New-Item -ItemType Directory -Force (Split-Path -Parent $target) | Out-Null
        Copy-Item -LiteralPath $file -Destination $target
    }
    $version = (Select-String -LiteralPath "$source\apps\api\pyproject.toml" -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
    Reset-Folder $Stage
    foreach ($folder in "runtime", "app", "licenses") {
        New-Item -ItemType Directory -Force (Join-Path $Stage $folder) | Out-Null
    }

    # -- 2. Python ---------------------------------------------------------------------------------
    Say "Python $pythonVersion with the locked packages"
    # not Invoke-Checked: "not found" is an answer here
    $found = uv python find $pythonVersion --managed-python --no-project
    if ($LASTEXITCODE -ne 0) {
        Invoke-Checked "installing Python" { uv python install $pythonVersion --no-bin --no-registry }
        $found = Invoke-Checked "finding Python" { uv python find $pythonVersion --managed-python --no-project }
    }
    $python = Join-Path $Stage "runtime\python"
    Copy-Tree (Split-Path -Parent $found) $python @("/XD", "__pycache__")
    # not used by the app: build files, Tk, tests, package tools
    Remove-Parts $python @(
        "include", "libs", "tcl", "Scripts", "BUILD", "Lib\test", "Lib\idlelib", "Lib\tkinter",
        "Lib\turtledemo", "Lib\turtle.py", "Lib\ensurepip", "Lib\EXTERNALLY-MANAGED", "Lib\site-packages\*",
        "DLLs\_test*.pyd", "DLLs\_ctypes_test.pyd", "DLLs\_tkinter.pyd", "DLLs\tcl86t.dll", "DLLs\tk86t.dll",
        "DLLs\zlib1.dll")
    $requirements = Join-Path $work "requirements.txt"
    Invoke-Checked "listing the locked packages" {
        uv export --quiet --project "$source\apps\api" --locked --no-default-groups --no-emit-project `
            --extra analytics-foundation --format requirements.txt --output-file $requirements | Out-Null
    }
    $staged = Join-Path $python "python.exe"
    Invoke-Checked "installing the locked packages" {
        uv pip install --quiet --python $staged --require-hashes --only-binary ":all:" --link-mode copy -r $requirements
    }
    $wheels = Join-Path $work "wheel"
    Reset-Folder $wheels
    Invoke-Checked "building the app's own package" {
        uv build --quiet --wheel --out-dir $wheels "$source\apps\api"
    }
    $wheel = (Get-ChildItem -LiteralPath $wheels -Filter *.whl).FullName
    Invoke-Checked "installing the app's own package" {
        uv pip install --quiet --python $staged --no-deps --link-mode copy $wheel
    }
    # Scripts\*.exe and direct_url.json contain this computer's folders; the rest is for developers
    Remove-Parts $python @(
        "Scripts", "include", "Lib\site-packages\bin", "Lib\site-packages\*.dist-info\direct_url.json",
        "Lib\site-packages\pyarrow\include", "Lib\site-packages\pyarrow\tests",
        "Lib\site-packages\pyarrow\*.lib", "Lib\site-packages\pyarrow\arrow*flight.dll",
        "Lib\site-packages\pyarrow\_flight*.pyd")

    # -- 3. PostgreSQL -----------------------------------------------------------------------------
    Say "PostgreSQL $postgresVersion"
    if (-not $PostgresDir) {
        $zip = Join-Path $work (Split-Path -Leaf $postgresUrl)
        if (-not (Test-Path -LiteralPath $zip)) {
            Invoke-Checked "downloading PostgreSQL" {
                & "$env:SystemRoot\System32\curl.exe" --fail --silent --show-error --location --retry 3 `
                    --output $zip $postgresUrl
            }
        }
        $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
        if ($hash -ne $postgresSha256) {
            Remove-Item -LiteralPath $zip
            throw "the PostgreSQL download has the wrong SHA-256: $hash"
        }
        $unpacked = Join-Path $work "postgresql"
        Reset-Folder $unpacked
        Invoke-Checked "unpacking PostgreSQL" {
            & "$env:SystemRoot\System32\tar.exe" -xf $zip -C $unpacked "pgsql/bin/*" "pgsql/lib/*" "pgsql/share/*"
        }
        $PostgresDir = Join-Path $unpacked "pgsql"
    }
    $shown = Invoke-Checked "asking PostgreSQL for its version" { & "$PostgresDir\bin\postgres.exe" --version }
    if ($shown -notmatch " $([regex]::Escape($postgresVersion))$") {
        throw "$PostgresDir is '$shown', the bundle needs $postgresVersion"
    }
    $pgsql = Join-Path $Stage "runtime\pgsql"
    # Languages that need Perl, Python or Tcl installed, and add-ons that are not PostgreSQL's own.
    $skipped = "plperl", "plpython", "pltcl", "plugin_debugger", "pldbgapi", "system_stats", "xml2", "pgxml"
    $skippedFiles = $skipped | ForEach-Object { "*$_*" }
    Copy-Tree "$PostgresDir\lib" "$pgsql\lib" (@("/XD", "pgxs", "pkgconfig", "/XF", "*.lib", "*.a") + $skippedFiles)
    Copy-Tree "$PostgresDir\share" "$pgsql\share" (@("/XD", "locale", "doc", "i18n", "/XF") + $skippedFiles)
    New-Item -ItemType Directory -Force "$pgsql\bin" | Out-Null
    $programs = "postgres", "initdb", "pg_ctl", "pg_dump", "pg_restore", "psql" |
        ForEach-Object { Join-Path $PostgresDir "bin\$_.exe" }
    $modules = (Get-ChildItem -LiteralPath "$pgsql\lib" -Filter *.dll).FullName
    $dlls = Invoke-Checked "finding the DLLs PostgreSQL needs" {
        & $staged -I -B "$PSScriptRoot\bundle.py" closure @programs @modules --from "$PostgresDir\bin"
    }
    $programs | ForEach-Object { Copy-Item -LiteralPath $_ -Destination "$pgsql\bin" }
    $dlls | ForEach-Object { Copy-Item -LiteralPath (Join-Path $PostgresDir "bin\$_") -Destination "$pgsql\bin" }

    # -- 4. web pages ------------------------------------------------------------------------------
    Say "Web pages"
    $env:CI = "true"  # pnpm must not ask questions
    # pnpm fetches the version that package.json names. The first fetch can fail once and then work.
    $pnpmPin = (Get-Content -Raw -LiteralPath "$source\package.json" | ConvertFrom-Json).packageManager -replace "^pnpm@", ""
    foreach ($try in 1..2) {
        $pnpmVersion = "$(pnpm --dir $source --version)".Trim()
        if ($LASTEXITCODE -eq 0) { break }
    }
    if ($pnpmVersion -ne $pnpmPin) { throw "pnpm is '$pnpmVersion', but package.json names $pnpmPin" }
    Write-Host "pnpm $pnpmVersion"
    Invoke-Checked "installing the web packages" { pnpm --dir $source install --frozen-lockfile }
    Invoke-Checked "building the web pages" { pnpm --dir "$source\apps\web" build }
    Invoke-Checked "checking the web pages for secrets" { pnpm --dir "$source\apps\web" check:bundle }
    Copy-Tree "$source\apps\web\dist" "$Stage\app\web" @("/XF", "*.map")

    # -- 5. settings and database steps ------------------------------------------------------------
    Copy-Tree "$source\config" "$Stage\app\config"
    Copy-Tree "$source\apps\api\migrations" "$Stage\app\migrations"
    Copy-Item -LiteralPath "$source\apps\api\alembic.ini" -Destination "$Stage\app"

    # -- 6. Visual C++ runtime ---------------------------------------------------------------------
    # Not part of Windows. Microsoft allows these files to be shipped beside a program that is built
    # with a licensed Visual Studio or Build Tools ("Distributable Code"); see packaging\README.md.
    $crt = Get-ChildItem -Path "${env:ProgramFiles}\Microsoft Visual Studio\*\*\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT",
        "${env:ProgramFiles(x86)}\Microsoft Visual Studio\*\*\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT" `
        -Directory -ErrorAction SilentlyContinue |
        Sort-Object { [version]($_.Parent.Parent.Name) } | Select-Object -Last 1
    if (-not $crt) { throw "the Visual C++ runtime files were not found (Visual Studio, VC\Redist\MSVC)" }
    Write-Host "Visual C++ runtime from $($crt.Parent.Parent.Name)"
    foreach ($place in $python, "$pgsql\bin") {
        Copy-Item -Path (Join-Path $crt.FullName "msvcp140*.dll"), (Join-Path $crt.FullName "vcruntime140*.dll") `
            -Destination $place -Force
    }

    # -- 7. licences and the rest ------------------------------------------------------------------
    Say "Licences"
    Copy-Item -LiteralPath "$source\LICENSE", "$source\NOTICE" -Destination $Stage
    Copy-Item -LiteralPath "$source\packaging\icon\agici.ico" -Destination $Stage
    Invoke-Checked "collecting the licences" {
        & $staged -I -B "$PSScriptRoot\licenses.py" --root $Stage --source $source --out "$Stage\licenses\THIRD-PARTY.txt"
    }
    if ($UpdateLicenses) {
        New-Item -ItemType Directory -Force "$root\licenses" | Out-Null
        Copy-Item -LiteralPath "$Stage\licenses\THIRD-PARTY.txt" -Destination "$root\licenses"
    }

    # -- 8. compile and check ----------------------------------------------------------------------
    Say "Checking"
    # The program folder is never written to, so Python's compiled files are made now. unchecked-hash:
    # they stay valid whatever the installer does to file times. -s: no build folder inside them.
    # -B: this Python must not write the same files itself at the same moment.
    Invoke-Checked "compiling the Python files" {
        & $staged -I -B -m compileall -q -f -j 0 --invalidation-mode unchecked-hash -s $python "$python\Lib"
    }
    Invoke-Checked "compiling the database steps" {
        & $staged -I -B -m compileall -q -f --invalidation-mode unchecked-hash -s $Stage "$Stage\app\migrations"
    }
    $forbidden = @("--forbid", $root, "--forbid", $work, "--forbid", $Stage)
    # On a build server the user folder has a common name that other projects' files contain too.
    if (-not $env:GITHUB_ACTIONS) { $forbidden += @("--forbid", $env:USERPROFILE) }
    Invoke-Checked "checking the bundle" { & $staged -I -B "$PSScriptRoot\bundle.py" check $Stage @forbidden }

    $all = Get-ChildItem -LiteralPath $Stage -Recurse -File -Force
    foreach ($part in "runtime\python", "runtime\pgsql", "app", "licenses") {
        $size = (Get-ChildItem -LiteralPath (Join-Path $Stage $part) -Recurse -File -Force | Measure-Object Length -Sum).Sum
        Write-Host ("  {0,-16} {1,7:N1} MB" -f $part, ($size / 1MB))
    }
    Write-Host ("Version {0}: {1} files, {2:N1} MB in {3}" -f $version, $all.Count,
        (($all | Measure-Object Length -Sum).Sum / 1MB), $Stage)
} finally {
    Pop-Location
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
}
