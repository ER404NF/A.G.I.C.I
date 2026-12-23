# Contributing

Thank you for helping. You do not have to be a programmer.

## Without code

- Try the app and [open an issue](https://github.com/ER404NF/A.G.I.C.I/issues) for anything that broke or confused you.
  Say what you clicked, what you expected and what happened. Add your Windows version and the app version.
- If you have a free Alpaca or Tiingo key, tell us whether that connection works.
- Correct the [user guide](docs/guide/README.md) or its English.

Never post a key, password, email address or log with private details. Report security holes
[privately](SECURITY.md). Please follow the [code of conduct](CODE_OF_CONDUCT.md).

## Rules for code

The project is built from a fixed specification, step by step. Open an issue before a large change.

1. Read [`AGENTS.md`](AGENTS.md). Its rules bind people and AI tools alike.
2. Check [`docs/PROGRESS.md`](docs/PROGRESS.md) and [`docs/evidence/`](docs/evidence/) for what exists and why.
3. `spec/CODING_ORDER.md` and the active milestone file in `spec/milestones/` count more than the task packets in
   `spec/tasks/`. A packet must never weaken a milestone requirement.

And always:

- **Virtual money only.** Nothing may switch on live trading or give an AI direct control over orders.
- No secrets in commits, logs, fixtures or screenshots. See `spec/SECURITY.md`.
- Never disable or weaken a test to make a change pass. If a requirement is truly blocked, mark the test
  `pytest.mark.skip` with the exact reason.
- A new architectural decision gets a record in [`docs/decisions/`](docs/decisions/) (template:
  `spec/adr/ADR_TEMPLATE.md`).
- Record what you built and why in `docs/evidence/M0X.md`.
- No feature may call a data provider directly. Everything goes through the provider registry. See
  [`docs/architecture/data-boundaries.md`](docs/architecture/data-boundaries.md) and
  [`docs/architecture/point-in-time.md`](docs/architecture/point-in-time.md).
- Commit messages say why, not only what.

By sending a change you agree that it is published under the [Apache License 2.0](LICENSE).

## Developer setup

You need Git, Python 3.13 with [`uv`](https://docs.astral.sh/uv/), Node.js 24 with [`pnpm`](https://pnpm.io/) 12, and
PostgreSQL 18 (your own, or through Docker). Rust is needed only for the crypto history worker in `crates/`. The exact
versions are pinned in `.python-version`, `package.json` and `rust-toolchain.toml`.

### Windows, the short way

```powershell
.\scripts\bootstrap.ps1   # first time: secret file, database if Docker exists, packages, migrations
.\scripts\dev.ps1         # start the API, the worker and the web page together
```

On Linux, macOS or WSL use `./scripts/bootstrap.sh` and `./scripts/dev.sh`. Add `-DryRun` or `--dry-run` to the first
one to see its steps. `dev` does not start PostgreSQL. The web page is at <http://127.0.0.1:5173>.

### By hand

```bash
cp .env.example .env                 # then adjust it; .env is never committed
docker compose up -d postgres        # or use your own PostgreSQL

cd apps/api
uv sync --locked --extra analytics-foundation
uv run alembic upgrade head
uv run trading-platform create-owner --email you@example.com
uv run uvicorn trading_platform.main:create_app --factory --reload
```

In other terminals:

```bash
cd apps/api && uv run trading-platform worker
```

```bash
pnpm install --frozen-lockfile
pnpm dev:web
```

- Keep `--extra analytics-foundation`. Without it `uv sync` removes packages the tests need.
- On Windows keep `--reload`, or use `uv run trading-platform api`. Plain `uvicorn` uses an event loop the database
  driver cannot run on.
- File secrets such as the database password are read from `secrets/`. See
  [`secrets/README.md`](secrets/README.md).
- For plain HTTP during development set `SESSION_COOKIE_NAME=trading_session_dev` and `SESSION_COOKIE_SECURE=false`.
- Forgot the owner password: [`docs/runbooks/lost-session.md`](docs/runbooks/lost-session.md).

### Load instruments

```bash
cd apps/api && uv run trading-platform instrument-master refresh --all
```

### Database changes

```bash
cd apps/api
uv run alembic revision --autogenerate -m "describe the change"
```

Read the generated file by hand before you commit it.

### API contract

After a change to an API route, run `pnpm api:generate`. It rewrites `packages/contracts/openapi.json` and
`apps/web/src/api/schema.d.ts`. Do not edit those by hand.

### The website

`site/` is plain HTML and CSS with no build step. Edit the files directly. The menu and footer are repeated in every
page, so change them in all six. To look at it, run `python -m http.server 8000 --directory site` and open
<http://127.0.0.1:8000/>. Keep links relative, because the site lives under `/A.G.I.C.I/`. Only `404.html` uses the full
path, so its links do not work in this local view.

## Before you send a change

```powershell
.\scripts\check.ps1      # Windows
```

```bash
./scripts/check.sh       # Linux, macOS, WSL
```

This runs the required backend and web checks. Single checks:

| Check | Command |
|---|---|
| Backend tests | `cd apps/api && uv run pytest -q` |
| Backend style | `uv run ruff check .` and `uv run ruff format --check .` |
| Web tests | `pnpm test:web` |
| Web types and style | `pnpm typecheck:web` and `pnpm lint:web` |
| Browser tests | `pnpm test:e2e:web` ([details](apps/web/README.md)) |
| Your setup | `cd apps/api && uv run trading-platform doctor` |

Then open a pull request and say what you tested.

## Where things are

| Folder | What |
|---|---|
| `apps/api` | The backend: Python, FastAPI, PostgreSQL |
| `apps/web` | The screens: React, TypeScript, Vite |
| `crates` | The crypto history worker: Rust |
| `config` | Data sources and instrument lists |
| `docs/runbooks` | How to run and repair each part ([start here](docs/runbooks/local-start.md)) |
| `docs/guide` | The user guide |
| `site` | The website |
| `spec` | The specification |
