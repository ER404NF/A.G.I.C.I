# How the Windows installer is made

| File | Does |
|---|---|
| `build.ps1` | Builds the exact installed folder ("stage") from a clean copy of the project |
| `smoke.ps1` | Starts a stage or an installed copy without a window, checks it, stops it |
| `agici.iss` | Inno Setup script: turns the stage into `AGICI-Setup-<version>.exe` |
| `test-installer.ps1` | Installs, tests, updates while running, uninstalls. For the build server |
| `bundle.py` | Finds the DLLs a program needs; checks a stage for missing DLLs and private files |
| `licenses.py`, `license-texts/` | Writes `licenses/THIRD-PARTY.txt`; stops on a licence we may not ship |
| `release_notes.py` | Takes the release text from `CHANGELOG.md` |
| `icon/make_icon.py` | Draws the app icon |

GitHub runs all of it: see `.github/workflows/release.yml`. The owner's checklist is
`docs/release/PUBLISHING-GUIDE.md`.

## Build it yourself

You need git, uv, Node.js 24, pnpm, and Visual Studio or its Build Tools.

```powershell
packaging\build.ps1 -PostgresDir "C:\Program Files\PostgreSQL\18"   # or leave it out: downloads 389 MB
packaging\smoke.ps1 -Root dist\stage
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" /DAppVersion=0.1.0 "/DStage=$PWD\dist\stage" packaging\agici.iss
```

`-PostgresDir` only reads `bin`, `lib` and `share`. It never touches a database. `build.ps1` works in
`C:\Users\Public\agici-build`, because some tools write their folder name into their output and that one names nobody.

After a dependency changed, run `build.ps1 -UpdateLicenses` and commit `licenses/THIRD-PARTY.txt`.

## What is pinned

- **Python and npm packages:** the two lock files. Python packages are installed with their hashes.
- **CPython:** the version in `build.ps1`. uv downloads the
  [python-build-standalone](https://github.com/astral-sh/python-build-standalone) build and checks its hash.
- **PostgreSQL:** version, address and SHA-256 in `build.ps1`. The file is the one on
  [EnterpriseDB's page](https://www.enterprisedb.com/download-postgresql-binaries); the hash is the one EnterpriseDB
  publishes beside it (address plus `.sha256`). For a new version change all three. A new major version cannot read an
  old database, so that needs a migration first.
- **GitHub actions:** commit numbers in the workflows.
- **Not pinned:** Inno Setup and the Visual C++ runtime files come with GitHub's Windows image.

The Rust worker in `crates/` is not shipped: it only loads Coinbase history, which the app does not use.

## Visual C++ runtime

PostgreSQL and some Python packages need `vcruntime140*.dll` and `msvcp140*.dll`. They are not part of
Windows, so they are placed beside the programs. Microsoft allows holders of a Visual Studio or Build Tools licence to
distribute unmodified files from `VC\Redist` with their program, also in the program's own folder
([list](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution),
[how](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)). Microsoft recommends its own
runtime installer instead because that one gets updates, but it needs administrator rights. So: make a new release when
Microsoft fixes a security hole in these files.

## Licences

`licenses.py` accepts permissive licences only. Five parts are weak copyleft and were reviewed: psycopg and
psycopg-binary (LGPL 3), libintl and libiconv inside PostgreSQL (LGPL), certifi (MPL 2.0). They are shipped unmodified,
as separate files that a user can replace, with their licence texts and a link to their source. Nothing under GPL, AGPL
or a non-commercial licence may be shipped; the build stops if a new package brings one.

## Signing (switched off)

The installer is not signed, so Windows shows a warning. [SignPath Foundation](https://signpath.org) signs open source
projects for free. What they ask ([terms](https://signpath.org/terms.html), read on 23 December 2026; they call part of
it a draft):

- An OSI-approved licence for all parts, no own closed parts. Windows system libraries may be included.
- The project is maintained, **has already been released** in the form to be signed, and its download page says what
  it does. So the first release is unsigned.
- Two-factor sign-in for every team member, on GitHub and SignPath.
- Named roles: authors, reviewers, and approvers. **A person approves every signing request.**
- A "Code signing policy" on the home page and linked from the download page, with the sentence "Free code signing
  provided by SignPath.io, certificate by SignPath Foundation", the roles, and the privacy policy.
- Product name and version set in every signed file. Files from other projects (PostgreSQL, Python) must **not** be
  signed with this certificate; they may be inside the signed installer.
- An uninstaller, and a warning before system settings are changed.

After they accept the project:

1. In SignPath, connect the GitHub repository. Create an artifact configuration for a zip file that contains
   `AGICI-Setup-*.exe` (sign that file) and `SHA256SUMS.txt` (leave as it is).
2. In GitHub, **Settings > Environments**, create `signing` and add the secret `SIGNPATH_API_TOKEN` there.
3. In **Settings > Secrets and variables > Actions > Variables**, add `SIGNPATH_ORGANIZATION_ID`,
   `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_POLICY_SLUG`, and at last `SIGNPATH_ENABLED` with the value `true`.

The Release workflow then waits up to 5 hours for the approval, and uses the signed file for the checksum, the
attestation and the draft. If signing fails, there is no draft. This path has never been run. Set `SIGNPATH_ENABLED` to
`false` to go back.
