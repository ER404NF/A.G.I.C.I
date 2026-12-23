# Release plan: first public version (v0.1.0 beta)

Owner request (2026-12-23): make the app ready to publish, at zero cost to the owner and to users.

## Decision

A free, open-source **Windows desktop app**: one installer, downloaded from GitHub Releases, with a free website on
GitHub Pages. It is not a hosted service: the app is single-owner, the free market-data keys are for each
person's own use, and local AI needs the user's own computer.

- Version `0.1.0`, labelled beta. Product name `A.G.I.C.I.`; installer file `AGICI-Setup-0.1.0.exe`.
- PAPER only. LIVE stays locked. Nothing here changes `AGENTS.md` or the spec's safety rules.
- No telemetry, no accounts with us, no server of ours.

## Installed layout

Program files (read-only, replaced on update): `%LOCALAPPDATA%\Programs\AGICI\`

    runtime\python\       relocatable CPython 3.13 with the locked non-dev dependencies and trading_platform + agici_desktop installed
    runtime\pgsql\        PostgreSQL 18 bin, lib, share (no pgAdmin, docs, symbols, StackBuilder)
    app\web\              the production web build (index.html, assets\)
    app\config\           copy of config\ (data_sources.yaml and news_sources.yaml)
    app\migrations\       plus app\alembic.ini
    licenses\  LICENSE  NOTICE

User data (never touched by install, update or uninstall unless the user agrees): `%LOCALAPPDATA%\AGICI\`

    settings.env  secrets\  postgres-data\  data\  logs\  backups\  window\

Launch command: `runtime\python\pythonw.exe -I -m agici_desktop` (`--quit` stops a running copy; `--reset-password` is
the Start menu entry "Reset A.G.I.C.I. password"; `--no-window` runs without a window, for tests). The launcher is a separate package from the API (`trading_platform`), in the same wheel. It finds the program root from
`AGICI_HOME` if set, otherwise from its own location; the data folder from `AGICI_DATA` if set (used by tests).

## API contract (all under /api/v1, same envelope and CSRF rules as the rest)

| Call | Access | Behaviour |
|---|---|---|
| `GET /setup/first-run` | public | `{desktop: bool, owner_required: bool}` |
| `POST /setup/owner` | public, desktop mode only | body `{token, email, password}`; 201 when created; 403 wrong token; 409 owner exists; 404 outside desktop mode; rate-limited |
| `POST /setup/reset-password` | public, desktop mode only | body `{token, password}`; 204, ends all sessions, signs nobody in; 403 wrong, used or expired token; 409 no account yet; 404 outside desktop mode; rate-limited |
| `GET /setup/keys` | owner | `{desktop, items: [{id, fields: [{name, label, secret, configured}]}]}`; never a value |
| `POST /setup/keys/{id}` | owner + CSRF | body `{values: {FIELD: "..."}}`; saves; returns `{restart_required: true}` |
| `POST /setup/keys/{id}/remove` | owner + CSRF | removes; same response |
| `POST /setup/instruments/refresh` | owner + CSRF, NOT in desktop mode | 404 in the installed app, whose list is built in; in a checkout it starts loading the instrument list as a job and returns the job |
| `POST /system/restart` | owner + CSRF, desktop only | API exits with code 75, launcher starts it again |

`{id}` is the connection id used by `GET /setup` (`forex`; plus `ai_nvidia`).
There is no form for Alpaca, FRED, Coinbase or the SEC address: they are off in the installed app (ADR-0103).
The launcher opens `/setup#token=<one-time token>` when no owner exists, `/setup#reset=<token>` for a password reset, otherwise `/`.

## No crypto prices in 0.1.0

Owner decision (2026-12-23): "skip crypto for now". 0.1.0 has no crypto prices and no simulated market. Coinbase is off and there
is no Bitstamp adapter. As a result, wallets and AI traders have no price source in this version; no text may promise otherwise.
The setup page says so for crypto (`GET /setup`, item `crypto`, state `NOT_BUILT`).
The search box reads "Search currency pairs…" (see the next section). This decision is newer than the wording in
`spec/milestones/M02.md`, which stays unedited.

## No US stocks in 0.1.0

Decision (2026-12-23): the installed app has 10 built-in currency pairs and nothing else to find. They are added at every start, with
or without a Tiingo token, and count as the instrument list being ready. The setup page says "US stocks: not available in this
version" (`GET /setup`, item `us_stocks`). There is no "load" button and no SEC address field.

- Nasdaq's site terms do not clearly allow the download of its lists (`docs/release/data-source-terms.md`).
- The SEC list cannot replace them: it only adds company details to stocks that already exist.
- ISO 20022, ECB and US Treasury lists would be names without data.

So the installed app contacts none of `www.nasdaqtrader.com`, `www.sec.gov`, `www.iso20022.org`, `data-api.ecb.europa.eu` and
`api.fiscaldata.treasury.gov`. ECB news from `www.ecb.europa.eu` is separate and stays. A development checkout keeps all lists.

## Ownership (one writer per file)

| Teammate | Owns |
|---|---|
| runtime | `apps/api/src/agici_desktop/`, `apps/api/src/trading_platform/{main.py,cli.py,core/,auth/,health/,meta/,api/router.py,api/routes/setup*.py,api/routes/system*.py}`, their tests, `apps/api/pyproject.toml`, `uv.lock`, `packages/contracts/`, `apps/web/src/api/schema.d.ts`, `.env.example`, new ADRs for this work |
| release | `packaging/`, `.github/`, `scripts/`, `Start.cmd`, `READ ME FIRST.txt`, `licenses/`, `NOTICE`, `NOTICE 2`, `.gitignore`, Dockerfiles, `compose.yaml` |
| web | `apps/web/` except `src/api/schema.d.ts` |
| quality | every other backend package and its tests, `crates/`, `docs/evidence/`, `docs/PROGRESS.md`, `docs/STATUS-REPORT.md` |
| site | `site/`, `README.md`, `CHANGELOG.md`, `PRIVACY.md`, `DISCLAIMER.md`, `SECURITY.md`, `CONTRIBUTING.md`, trademark file, `docs/guide/`, `docs/release/` except this file |

Need a change in someone else's file? Send that teammate a message naming the file and the change.
