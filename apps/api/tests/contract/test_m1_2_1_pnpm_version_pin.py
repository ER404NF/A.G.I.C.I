"""M1.2.1/M1.53: pnpm's version must be pinned exactly, and the one
place `frontend.yml` hardcodes that pin (`pnpm/action-setup`, since its
auto-detection from `packageManager` can't be verified without a real
GitHub Actions run — see that workflow's own comment) must stay in
sync with `package.json`'s `packageManager` field. Nothing enforced
this before; the workflow file's comment ("Keep this in sync with
root package.json's packageManager field") relied entirely on human
diligence.

Source: spec/milestones/M01.md, M1.2.1 (exact pnpm version pinned),
M1.28.2 (frontend.yml), M1.53 (Definition of Done: "exact
package-manager version pinned").
"""

import json
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]

_PACKAGE_MANAGER_PATTERN = re.compile(r"^pnpm@(\d+\.\d+\.\d+)$")


def _read_package_manager_version() -> str:
    package_json = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))
    package_manager = package_json["packageManager"]
    match = _PACKAGE_MANAGER_PATTERN.match(package_manager)
    assert match, (
        f"package.json's packageManager ({package_manager!r}) must be an exact "
        "'pnpm@X.Y.Z' pin, not a range or missing patch version (M1.2.1)."
    )
    return match.group(1)


def _read_frontend_workflow_pnpm_version() -> str:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "frontend.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["test"]["steps"]
    for step in steps:
        if step.get("uses", "").startswith("pnpm/action-setup"):
            return str(step["with"]["version"])
    raise AssertionError("frontend.yml has no pnpm/action-setup step to check")


def test_package_manager_field_is_an_exact_version_pin() -> None:
    _read_package_manager_version()  # raises its own assertion if not exact


def test_frontend_workflow_pnpm_version_matches_package_json() -> None:
    package_json_version = _read_package_manager_version()
    workflow_version = _read_frontend_workflow_pnpm_version()
    assert workflow_version == package_json_version, (
        f"frontend.yml pins pnpm/action-setup to {workflow_version!r} but "
        f"package.json's packageManager pins {package_json_version!r} — these "
        "must stay in sync (frontend.yml's own comment says so; this test "
        "enforces it instead of relying on that comment alone)."
    )
