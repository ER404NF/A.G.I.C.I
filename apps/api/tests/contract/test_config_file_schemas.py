"""
Compose and GitHub Actions files against their published JSON schemas, plus the repository rules the
schemas cannot express (CLOSEOUT 01-03, 01-05).

Neither Docker nor GitHub Actions is available on the development host, so these files have never
been run. What can be checked from the files alone is checked here: they match the schema, every
action is pinned to a release tag, every job dependency and referenced script exists, and the
workflows ask for read-only repository access. The schemas are saved copies
(tests/fixtures/schemas/README.md) so the check runs offline; both accept some unknown keys, so
passing is a structure check, not a typo check.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft7Validator

REPO_ROOT = Path(__file__).resolve().parents[4]
SCHEMAS = Path(__file__).resolve().parents[1] / "fixtures" / "schemas"
WORKFLOWS = sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml"))


def _validate(document: Any, schema_file: str) -> list[str]:
    schema = json.loads((SCHEMAS / schema_file).read_text(encoding="utf-8"))
    validator = Draft7Validator(schema)
    return [
        f"{'/'.join(str(p) for p in e.path)}: {e.message[:160]}"
        for e in sorted(validator.iter_errors(document), key=lambda e: list(e.path))
    ]


def _load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    # YAML 1.1 reads a bare `on` key as the boolean True; the files quote it, and this keeps the
    # check honest
    assert True not in data, f'{path.name}: write "on" in quotes'
    return data


def test_there_are_workflows_to_check() -> None:
    assert [w.name for w in WORKFLOWS] == [
        "backend.yml",
        "frontend.yml",
        "integration.yml",
        "pages.yml",  # the public website
        "release.yml",  # the Windows installer
        "rust.yml",  # ADR-0090: the Rust pilot's build, lint and differential tests
    ]


def test_the_compose_file_matches_the_compose_specification() -> None:
    document = yaml.safe_load((REPO_ROOT / "compose.yaml").read_text(encoding="utf-8"))
    assert _validate(document, "compose-spec.json") == []


def test_the_schema_check_really_rejects_a_broken_compose_file() -> None:
    assert _validate({"services": {"a": {"image": "x", "depends_on": 5}}}, "compose-spec.json")


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_each_workflow_matches_the_github_workflow_schema(workflow: Path) -> None:
    assert _validate(_load(workflow), "github-workflow.json") == []


def test_the_schema_check_really_rejects_a_broken_workflow() -> None:
    broken = {"on": "push", "jobs": {"a": {"runs-on": "ubuntu-latest", "steps": [{"run": 5}]}}}
    assert _validate(broken, "github-workflow.json")


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_every_action_is_pinned_to_a_release_tag(workflow: Path) -> None:
    text = workflow.read_text(encoding="utf-8")
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, re.MULTILINE)
    assert uses, workflow.name
    for reference in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@(v\d+(\.\d+)*|[0-9a-f]{40})", reference), reference


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_workflows_ask_for_read_only_repository_access(workflow: Path) -> None:
    document = _load(workflow)
    assert document["permissions"] == {"contents": "read"}
    assert "pull_request_target" not in document["on"]


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda w: w.name)
def test_every_job_dependency_exists(workflow: Path) -> None:
    jobs = _load(workflow)["jobs"]
    for name, job in jobs.items():
        needs = job.get("needs", [])
        for dependency in [needs] if isinstance(needs, str) else needs:
            assert dependency in jobs, (name, dependency)


def test_every_script_a_workflow_runs_exists() -> None:
    package_scripts = {
        "apps/web": json.loads((REPO_ROOT / "apps/web/package.json").read_text("utf-8"))["scripts"],
        ".": json.loads((REPO_ROOT / "package.json").read_text("utf-8"))["scripts"],
    }
    for workflow in WORKFLOWS:
        document = _load(workflow)
        default_dir = document["jobs"].get("test", {}).get("defaults", {}).get("run", {})
        for job_name, job in document["jobs"].items():
            job_dir = job.get("defaults", {}).get("run", {}).get("working-directory", default_dir)
            for step in job.get("steps", []):
                run = step.get("run", "")
                directory = step.get("working-directory", job_dir or ".")
                for path in re.findall(r"(?:node|bash|sh)\s+(scripts/\S+)", run):
                    assert (REPO_ROOT / path).is_file(), (workflow.name, job_name, path)
                for script in re.findall(r"pnpm\s+(?!exec|install|--)([\w:-]+)", run):
                    known = package_scripts.get(str(directory), package_scripts["."])
                    assert script in known, (workflow.name, job_name, script, directory)
