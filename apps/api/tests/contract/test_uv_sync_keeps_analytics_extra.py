"""Recurring bug guard: a plain `uv sync` (no `--extra
analytics-foundation`) silently uninstalls `duckdb`/`pyarrow`/`pytz`,
breaking collection of
`tests/integration/test_parquet_duckdb_foundation.py` (M1.35). This
exact bug was found and fixed independently 6 times this session —
`scripts/check.sh`, `scripts/check.ps1`, `.github/workflows/backend.yml`,
`Makefile`'s `api-sync` target, the root `README.md`'s own Windows
quick-start command block, and `docs/runbooks/local-start.md`'s
equivalent step — each time by a manual re-read, not an automated
check, until this test existed. Both docs slipped through even after
this guard was first written, because they weren't yet in
`_CANDIDATE_FILES` — both are now, closing that recurring gap.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]

_CANDIDATE_FILES = [
    REPO_ROOT / "Makefile",
    REPO_ROOT / "scripts" / "check.sh",
    REPO_ROOT / "scripts" / "check.ps1",
    REPO_ROOT / ".github" / "workflows" / "backend.yml",
    REPO_ROOT / "apps" / "api" / "Dockerfile",
    REPO_ROOT / "README.md",
    REPO_ROOT / "docs" / "runbooks" / "local-start.md",
]

_REQUIRED_FLAGS = ("--extra analytics-foundation", "--all-extras")


def _is_real_invocation_line(stripped: str) -> bool:
    if stripped.startswith("#") or stripped.startswith("@echo"):
        return False
    lowered = stripped.lower()
    if lowered.startswith("echo") or "write-host" in lowered:
        return False
    return "uv sync" in stripped


def test_every_uv_sync_invocation_keeps_the_analytics_foundation_extra() -> None:
    violations: list[str] = []
    for path in _CANDIDATE_FILES:
        if not path.is_file():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.strip()
            if not _is_real_invocation_line(stripped):
                continue
            if not any(flag in line for flag in _REQUIRED_FLAGS):
                violations.append(f"{path.relative_to(REPO_ROOT)}:{lineno}: {stripped}")
    assert not violations, (
        "A `uv sync` invocation is missing `--extra analytics-foundation` "
        "(or `--all-extras`) — this silently uninstalls duckdb/pyarrow/pytz "
        "and breaks M1.35's test collection:\n" + "\n".join(violations)
    )
