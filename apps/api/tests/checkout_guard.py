"""No test run may change the settings or secrets of the checkout it runs in.

A test that forgot to point the app at a temporary file once wrote a made-up key into the real
``.env``. This compares size, time and hash before and after the run and fails it on any change.
Only file names are ever shown. Someone editing the file during a run fails it too; run it again.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

State = dict[str, tuple[int, int, str]]


def state_of(root: Path) -> State:
    secrets = root / "secrets"
    files = [root / ".env", *(secrets.rglob("*") if secrets.is_dir() else ())]
    found: State = {}
    for path in files:
        if path.is_file():
            stat = path.stat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            found[path.relative_to(root).as_posix()] = (stat.st_size, stat.st_mtime_ns, digest)
    return found


def changed(before: State, after: State) -> list[str]:
    """Names only: a caller may print this."""

    return sorted(n for n in before.keys() | after.keys() if before.get(n) != after.get(n))


@pytest.fixture(scope="session", autouse=True)
def checkout_settings_stay_untouched() -> Iterator[None]:
    before = state_of(REPO_ROOT)
    yield
    names = changed(before, state_of(REPO_ROOT))
    if names:
        pytest.fail(f"this test run changed the checkout's own files: {names}", pytrace=False)
