"""M1.30 Dependency-security policy: "no install-from-random-git-commit
dependency unless explicitly approved." Checkable today without any
infrastructure — scan the backend's own dependency declarations for a
git-sourced dependency specifier, which `uv`/pip both support via
`package @ git+https://...` or a `[tool.uv.sources]` git table, and
which this project has never needed so far.

Source: spec/milestones/M01.md, M1.30.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
PYPROJECT = REPO_ROOT / "apps" / "api" / "pyproject.toml"


def test_no_git_sourced_dependency_in_pyproject() -> None:
    text = PYPROJECT.read_text(encoding="utf-8")
    assert "git+" not in text, (
        "M1.30 violation — a git-commit-sourced dependency was found in "
        f"{PYPROJECT.relative_to(REPO_ROOT)}. Per M1.30: 'no "
        "install-from-random-git-commit dependency unless explicitly "
        "approved.'"
    )
