# Contributing

This repository is built from a fixed, milestone-driven specification
(`spec/milestones/M0X.md`), not ad hoc feature requests. Before making
a change:

1. Read [`AGENTS.md`](AGENTS.md) — it defines the read order, hard
   rules, and stop conditions for any AI-assisted change.
2. Check [`docs/PROGRESS.md`](docs/PROGRESS.md) and
   [`docs/evidence/`](docs/evidence/) for what is already built and
   why, so you don't duplicate or contradict existing decisions.
3. `spec/CODING_ORDER.md` and the active milestone file
   (`spec/milestones/M0X.md`) are authoritative over the task packets
   under `spec/tasks/` — a task packet must never be used to weaken or
   omit a milestone requirement (see `AGENTS.md`'s "Hard rules").

## Before submitting a change

Run the same checks CI runs, locally, for free:

```bash
./scripts/check.sh      # Linux/macOS/WSL
```

```powershell
.\scripts\check.ps1      # Windows
```

This reproduces every mandatory backend *and* frontend check (lint,
format, mypy, tests for the backend; lint, typecheck, tests, build for
the frontend) without needing GitHub Actions (M1.28.1's zero-budget
cost policy). `integration.yml`'s checks — real PostgreSQL,
migrations, Playwright E2E — stay out of scope until Docker/PostgreSQL
is available in the environment running this.

## Conventions

- No secrets in commits, logs, fixtures, or screenshots — see
  [`SECURITY.md`](SECURITY.md) and `spec/SECURITY.md`.
- New architectural decisions get an ADR under
  [`docs/decisions/`](docs/decisions/) (see `spec/adr/ADR_TEMPLATE.md`).
- Record what you built and why in `docs/evidence/M0X.md`, following
  the existing entries' format — future readers (human or AI) rely on
  this to avoid re-deriving already-settled reasoning.
- Never disable or weaken a test to make a change pass; if a
  requirement is genuinely blocked (missing infrastructure, unbuilt
  dependency), mark it `pytest.mark.skip` with a specific reason,
  never delete or silently pass it.

## Commit messages

Focus on *why*, not just *what* — the diff already shows what changed.
