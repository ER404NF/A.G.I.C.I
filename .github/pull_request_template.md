<!-- See CONTRIBUTING.md before opening a PR. -->

## What and why

<!-- What changed, and why — the diff already shows what; explain the
reasoning a reviewer can't get from the diff alone. -->

## Milestone / spec reference

<!-- e.g. "M1.20 Observability hook" — which spec/milestones/M0X.md
section this addresses, if any. -->

## Checklist

- [ ] `./scripts/check.sh` (or `.\scripts\check.ps1` on Windows) passes
      locally — backend lint/format/mypy/tests and frontend
      lint/typecheck/tests/build.
- [ ] `docs/evidence/M0X.md` updated with what was built and how it
      was verified (real run, not assumed).
- [ ] `docs/PROGRESS.md` updated if this changes overall build status.
- [ ] New architectural decisions have an ADR under `docs/decisions/`.
- [ ] No secrets in this diff (check `git status`/`git diff` for
      anything under `secrets/`, `.env`, or a hardcoded credential).
- [ ] No test was disabled or weakened to make this pass — a genuinely
      blocked requirement is `pytest.mark.skip`'d with a reason, not
      deleted or silently passed.

## Testing

<!-- What you actually ran, and what it showed — not just "added tests". -->
