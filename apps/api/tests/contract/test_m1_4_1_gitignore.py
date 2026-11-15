"""M1.4.1's own required acceptance test, automated: "create a fake
`.env`, `secrets/alpaca_key`, and `data/raw/test.csv`; `git status
--ignored` must show them ignored." This had only ever been checked
manually (asserted in `.gitignore`'s own comment about the nested-
`.gitkeep` fix) and never turned into a permanent, automated test.

Uses `git check-ignore <path>` rather than creating and deleting real
files — confirmed empirically that it works purely on pathname pattern
matching against `.gitignore`, regardless of whether the file actually
exists, so this needs no throwaway files or cleanup at all.

Source: spec/milestones/M01.md, M1.4.1.
"""

import subprocess
from pathlib import Path

import pytest

REPO_ROOT_MARKER = "compose.yaml"  # a file only at the real repo root


def _repo_root() -> Path:
    path = Path(__file__).resolve()
    for parent in path.parents:
        if (parent / REPO_ROOT_MARKER).is_file():
            return parent
    raise RuntimeError(f"could not locate repo root (looked for {REPO_ROOT_MARKER})")


REPO_ROOT = _repo_root()


def _is_ignored(relative_path: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", relative_path],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=10,
    )
    return result.returncode == 0


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "secrets/alpaca_key",
        "data/raw/test.csv",
        "data/normalized/test.parquet",
        "data/parquet/test.parquet",
        "data/imports/test.csv",
    ],
)
def test_m1_4_1_required_paths_are_ignored(path: str) -> None:
    assert _is_ignored(path), f"{path} must be gitignored per M1.4.1"


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        "secrets/README.md",
        # Regression coverage for the real nested-.gitkeep bug found and
        # fixed this session: a naive `data/raw/*` + `!data/**/.gitkeep`
        # pattern un-ignores .gitkeep only at the top level, not inside a
        # provider subdirectory — confirm the actual fix (`data/raw/**` +
        # `!data/raw/**/`) still traverses into subdirectories.
        "data/raw/some_provider/.gitkeep",
        "data/normalized/some_class/.gitkeep",
        "data/parquet/some_dataset/.gitkeep",
        "data/imports/some_source/.gitkeep",
        "data/raw/some_provider/README.md",
    ],
)
def test_m1_4_1_negated_paths_are_not_ignored(path: str) -> None:
    assert not _is_ignored(path), f"{path} must NOT be gitignored per M1.4.1's negation rules"
