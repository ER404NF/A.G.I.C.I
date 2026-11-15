"""M1.51 Do/Don't — project-wide rules for future AI coding. Most of
the "Do" list is already covered by other dedicated tests (typed
config, opaque sessions, migrations, correlation IDs, clock
abstraction, etc.) and most "Don't" items have nothing to violate yet
(no frontend, no broker, no jobs). 3 "Don't" items ARE checkable
today and are turned into permanent, automated gates here instead of
one-off manual greps, matching the pattern already used for M1.32:

- don't use floating `latest` dependency/container tags in release
  artifacts;
- don't use SQLite as a substitute for PostgreSQL integration tests;
- don't run schema migrations automatically on every production API
  startup.

Source: spec/milestones/M01.md, M1.51.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "trading_platform"
TESTS_ROOT = Path(__file__).resolve().parents[2] / "tests"

_IMAGE_TAG_FILES = [
    REPO_ROOT / "compose.yaml",
    REPO_ROOT / ".github" / "workflows" / "backend.yml",
]

_IMAGE_LINE = re.compile(r"^\s*image:\s*\S+", re.MULTILINE)


def test_no_floating_latest_image_tags() -> None:
    violations: list[str] = []
    for path in _IMAGE_TAG_FILES:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for match in _IMAGE_LINE.finditer(text):
            line = match.group(0)
            if line.endswith(":latest") or line.rstrip().endswith("latest"):
                violations.append(f"{path.relative_to(REPO_ROOT)}: {line.strip()}")
    assert not violations, (
        "M1.51 violation — floating `latest` image tag found (pin an "
        "explicit version instead):\n" + "\n".join(violations)
    )


_SQLITE_USAGE = re.compile(r"sqlite3|aiosqlite|sqlite://|sqlite\+", re.IGNORECASE)


def test_no_sqlite_used_as_a_postgres_substitute() -> None:
    """Matches actual driver/connection-string usage, not the bare
    word 'sqlite' — which would otherwise flag this very test (and any
    other file merely discussing the rule) as a false positive."""

    this_file = Path(__file__).resolve()
    violations: list[str] = []
    for root in (SRC_ROOT, TESTS_ROOT):
        for path in root.rglob("*.py"):
            if path.resolve() == this_file:
                continue
            if _SQLITE_USAGE.search(path.read_text(encoding="utf-8")):
                violations.append(str(path.relative_to(REPO_ROOT)))
    pyproject = REPO_ROOT / "apps" / "api" / "pyproject.toml"
    if _SQLITE_USAGE.search(pyproject.read_text(encoding="utf-8")):
        violations.append(str(pyproject.relative_to(REPO_ROOT)))
    assert not violations, (
        "M1.51 violation — SQLite driver/connection-string usage found "
        "where only real PostgreSQL integration tests are allowed:\n" + "\n".join(violations)
    )


def test_main_module_never_imports_alembic() -> None:
    """M1.51: 'don't run schema migrations automatically on every
    production API startup.' `main.py`'s app-factory/lifespan must
    never import or invoke Alembic — migrations are a deliberate,
    separate `alembic upgrade head` step (see docs/runbooks), never an
    automatic side effect of starting the API process."""

    main_source = (SRC_ROOT / "main.py").read_text(encoding="utf-8")
    assert "alembic" not in main_source.lower()
