"""M1.2.1/M1.53: PostgreSQL's pinned major version must agree between
`compose.yaml` (local development) and `backend.yml` (CI's service
container) — the same drift-risk category as the pnpm/Python
version-pin tests. Both currently declare `postgres:18` independently;
nothing previously checked they matched, or that the version is the
one M1.2.1/ADR-0002 actually mandate.

Source: spec/milestones/M01.md, M1.2.1 (PostgreSQL 18), M1.7.1,
M1.24.1 (compose.yaml), M1.28.2 (backend.yml), M1.49 (ADR-0002).
"""

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
_REQUIRED_POSTGRES_MAJOR = "18"
_IMAGE_PATTERN = re.compile(r"^postgres:(\d+)$")


def _read_compose_postgres_version() -> str:
    compose = yaml.safe_load((REPO_ROOT / "compose.yaml").read_text(encoding="utf-8"))
    image = compose["services"]["postgres"]["image"]
    match = _IMAGE_PATTERN.match(image)
    assert match, f"compose.yaml's postgres image ({image!r}) must be an exact 'postgres:NN' pin."
    return match.group(1)


def _read_backend_workflow_postgres_version() -> str:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "backend.yml").read_text(encoding="utf-8")
    )
    image = workflow["jobs"]["test"]["services"]["postgres"]["image"]
    match = _IMAGE_PATTERN.match(image)
    assert match, f"backend.yml's postgres image ({image!r}) must be an exact 'postgres:NN' pin."
    return match.group(1)


def test_compose_and_backend_workflow_postgres_versions_agree() -> None:
    compose_version = _read_compose_postgres_version()
    workflow_version = _read_backend_workflow_postgres_version()
    assert compose_version == workflow_version == _REQUIRED_POSTGRES_MAJOR, (
        f"PostgreSQL version pins disagree or don't match M1.2.1's required "
        f"{_REQUIRED_POSTGRES_MAJOR}: compose.yaml={compose_version!r}, "
        f"backend.yml={workflow_version!r}."
    )
