# Repository coding instructions

Follow `AGENTS.md` and the active task under `spec/tasks/`.

This repository is specification-first and PAPER-first. Read the active
milestone before editing. Preserve deterministic boundaries: AI may
research/propose, but strategy compilation, risk authorization and
broker execution are deterministic application responsibilities. Never
enable LIVE or add secrets to the repository.

Build/test commands must be documented as soon as M01 bootstrap
materializes them. Do not guess commands before the corresponding
project files exist.

When external APIs or package versions are involved, consult
`spec/sources/REVERIFY_QUEUE.json` and verify current official
documentation before implementation.
