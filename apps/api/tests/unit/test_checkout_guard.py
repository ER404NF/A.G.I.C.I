from __future__ import annotations

import os
from pathlib import Path

from tests.checkout_guard import changed, state_of


def test_every_kind_of_change_is_noticed_and_only_named(tmp_path: Path) -> None:
    (tmp_path / "secrets").mkdir()
    env, secret = tmp_path / ".env", tmp_path / "secrets" / "pw"
    env.write_text("A=value-1")
    secret.write_text("value-2")
    before = state_of(tmp_path)
    assert changed(before, state_of(tmp_path)) == []
    env.write_text("A=value-3")  # same size
    stat = secret.stat()
    os.utime(secret, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))  # same content
    (tmp_path / "secrets" / "new").touch()
    names = changed(before, state_of(tmp_path))
    assert names == [".env", "secrets/new", "secrets/pw"]
    env.unlink()
    assert ".env" in changed(before, state_of(tmp_path))
