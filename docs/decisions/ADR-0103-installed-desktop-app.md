# ADR-0103: The installed desktop app

Date: 2026-12-23. Status: accepted for v0.1.0 beta (owner request: make the app ready to publish; plan in
`docs/release/RELEASE-PLAN.md`).

## Context

The app ran from a source checkout: a terminal, Docker or an own PostgreSQL, `.env`, `create-owner`. People who download it
have none of that. It stays a single-owner program on one computer. PAPER only; LIVE stays locked.

## Decision

### 1. The launcher is a separate program

- `apps/api/src/agici_desktop` (`python -I -m agici_desktop`) starts the bundled PostgreSQL, the API, the worker and the news
  collector, opens the window and stops everything, the database last. It is a second package in the same wheel.
- **Why separate:** a program that answers web requests must not be able to start programs. `trading_platform` still contains
  no process-spawning code and `test_m1_32_security_boundaries.py` is unchanged.
  `tests/contract/test_desktop_separation.py` adds: nothing in `trading_platform` names the launcher, `create_app()` does not
  load it, one launcher module starts programs, always with an argument list and never through a shell.
- The API can tell the launcher one thing, by its exit status: 75 means "start me again". The launcher reads two answers
  of the API: is it healthy, and is an owner missing. Neither becomes part of a command.
- A Windows job object ends every child if the launcher dies in any way.

### 2. One loopback origin, plain HTTP

- The API serves the web build on `127.0.0.1`; there is no CORS. Unknown `Host` names get 403 (DNS rebinding).
- The API opens its port with `SO_EXCLUSIVEADDRUSE`, and the launcher calls it ready only if its own child is the listener.
  Otherwise Windows lets a second program share the port and answer in its place.
- There is no certificate for a loopback address, so the session cookie is not `Secure` and not `__Host-`. This is allowed only
  with `DESKTOP_MODE`, which itself requires `APP_HOST=127.0.0.1`. The traffic never leaves the computer.
- **Accepted limit:** browsers share cookies between ports of one host. Another local web server opened in the SAME browser
  profile could receive the cookie. The app window has its own profile; only the default-browser fallback is exposed.
- Content-Security-Policy: scripts only from the app, connections only to the app and to one GitHub address (the update check,
  sent only when the user presses the button). Inline *style* is allowed because the chart and dialog libraries need it.

### 3. First owner without a terminal

M1.8.3 says there is no public registration. `POST /setup/owner` is not one: it exists only in desktop mode, only while there is
no owner, and only with a one-time token. The launcher makes the token at each start, gives the API its SHA-256 only, and puts the
token after `#` in the window's address, which browsers never send to a server. Wrong tokens are counted, limited and audited; a
database lock makes simultaneous requests create one owner.

### 4. Forgotten password

- `--reset-password` (Start menu) writes the hash of a fresh token and an end time, 15 minutes later, to a private file and opens
  the window at `/setup#reset=...`. `POST /setup/reset-password` needs that token; deleting the file is what makes it single use.
- It reuses `create-owner --recover`: new password, every session revoked, audit event. It signs nobody in.
- Whoever can start programs as this Windows user can reset the password. That person can already read the database files, so
  this gives nothing away. A web request alone can never reset anything.
- **Accepted limit:** a program running as the same user can read the token in the browser's command line.

### Password fields in the API description

`test_m1_security.py` allowed a field named `password` in the login form only. The owner approved exactly two more on 2026-12-23:
`OwnerCreateIn` and `PasswordResetIn`. Both are inputs. `tests/contract/test_password_inputs.py` is stricter in return: only these
three schemas may have the field, it is write-only, and no response can reach one, however deeply nested.

### 5. Keys typed into the app

- Owner and CSRF required. Write-only: no response, log or audit event contains a value.
- Saved in `settings.env` in the user's data folder, readable by that Windows user only, NOT encrypted. A strict character list
  makes it impossible to add a second setting. Used after a restart.
- The server writes only the file named by the launcher, never the `.env` of a checkout.
- Paths, ports and modes come from the launcher's environment, which wins over the file; inherited variables are dropped.

### 6. Providers in the installed app

Terms decide, not technique. `OFF_IN_DESKTOP_APP` in `core/config.py` hides the Alpaca and FRED keys and the SEC address from every reader;
`MARKET_DATA_COINBASE_ENABLED` is off by default and forced off in desktop mode. No saved setting can change either. To allow Alpaca
later, remove its names from that one set. The Rust history worker only loads Coinbase data and is not shipped.

The installed app downloads no instrument list. Its instruments are the 10 built-in currency pairs, added at every start. Nasdaq's
terms do not clearly allow its lists. The SEC list only adds details to stocks those lists created, so alone it adds no name
(`tests/integration/test_installed_app_instruments_postgres.py`), and asking for an email address in return for nothing would be
wrong. The ISO, ECB and US Treasury lists would be names without data. Three things enforce this in desktop mode: the API answers
404, the job refuses to run, and the settings hide the SEC address. A checkout is unchanged.

The lock file was updated before the release for published advisories. certifi: GHSA-6q48-6c7w-9gw2. Mako: CVE-2026-102991.
opentelemetry-api: CVE-2026-126360 and GHSA-xcq7-p3pf-p88h.

### 7. Data and updates

- PostgreSQL listens on 127.0.0.1 with scram and a random password. Before a migration changes an existing database, `pg_dump`
  saves it; if that fails nothing is changed. Three copies are kept. Data from a newer version is refused with a message.
- A backup leaves out the rows of the three `latest_market_*` tables. They refill by themselves, and a price source's terms may
  forbid copies (Tiingo). This is a second line of defence only: the live service itself must not store Tiingo prices.
- PostgreSQL cannot open folders with non-English letters. The short 8.3 name is used, and where a drive has none, two links in a
  randomly named private folder under ProgramData. They are removed after the server stops.
- The version has one source, `apps/api/pyproject.toml`.

## Not done

No in-app backup or restore. Filings, company figures, the event calendar and macro values are not collected in the installed app.
Page settings kept by the browser are lost if the port changes.
