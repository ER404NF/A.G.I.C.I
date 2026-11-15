"""M1.2.1/M1.53: Python's pinned version must agree everywhere it's
declared — root `.python-version`, `apps/api/.python-version`, and
`backend.yml`'s `actions/setup-python` step. Nothing previously
enforced these 3 independent declarations stayed in sync, the same
category of gap the pnpm version-pin test closes for
`package.json`/`frontend.yml`.

Source: spec/milestones/M01.md, M1.2.1 (Python 3.13 pinned),
M1.28.2 (backend.yml), M1.53 (Definition of Done: "exact
package-manager version pinned" — the same discipline applies to the
runtime version pin).
"""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]


def _read_backend_workflow_python_version() -> str:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "backend.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["test"]["steps"]
    for step in steps:
        if step.get("uses", "").startswith("actions/setup-python"):
            return str(step["with"]["python-version"])
    raise AssertionError("backend.yml has no actions/setup-python step to check")


def test_python_version_files_and_backend_workflow_agree() -> None:
    root_version = (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip()
    api_version = (
        (REPO_ROOT / "apps" / "api" / ".python-version").read_text(encoding="utf-8").strip()
    )
    workflow_version = _read_backend_workflow_python_version()

    assert root_version == api_version == workflow_version, (
        f"Python version pins disagree: root .python-version={root_version!r}, "
        f"apps/api/.python-version={api_version!r}, "
        f"backend.yml actions/setup-python={workflow_version!r} — all 3 must match."
    )
