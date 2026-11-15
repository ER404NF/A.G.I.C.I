"""M1.7.4: the Alembic scaffold itself.

No PostgreSQL exists in this environment, so nothing here runs
``alembic upgrade head`` for real. Instead:

- ``heads``/``history`` are genuinely DB-independent Alembic commands
  (they only read the local ``migrations/versions/`` directory) and
  are run for real, as a subprocess, exactly as a developer would.
- ``upgrade head --sql`` (offline mode) is also DB-independent — it
  needs a valid ``Settings`` (for the dialect/URL) but never connects
  — and is run for real too, verifying ``env.py``'s offline path
  actually produces valid transactional SQL.

A throwaway, gitignored secret file is created under ``tmp_path`` (not
the real ``secrets/`` directory) purely so ``Settings`` can construct
inside the subprocess; nothing here touches the real repo state.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
API_ROOT = REPO_ROOT / "apps" / "api"


def _run_alembic(args: list[str], tmp_path: Path, env_overrides: dict[str, str] | None = None):
    password_file = tmp_path / "postgres_password"
    password_file.write_text("throwaway-test-secret", encoding="utf-8")

    env = {
        "POSTGRES_PASSWORD_FILE": str(password_file),
        "DATA_ROOT": str(tmp_path),
        "DATA_SOURCE_CONFIG": str(REPO_ROOT / "config" / "data_sources.yaml"),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATH": os.environ.get("PATH", ""),
    }
    if env_overrides:
        env.update(env_overrides)

    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(API_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_alembic_ini_and_migrations_scaffold_exist() -> None:
    assert (API_ROOT / "alembic.ini").is_file()
    assert (API_ROOT / "migrations" / "env.py").is_file()
    assert (API_ROOT / "migrations" / "script.py.mako").is_file()
    assert (API_ROOT / "migrations" / "versions").is_dir()


def test_heads_and_history_work_without_a_database(tmp_path: Path) -> None:
    heads = _run_alembic(["heads"], tmp_path)
    assert heads.returncode == 0, heads.stderr

    history = _run_alembic(["history"], tmp_path)
    assert history.returncode == 0, history.stderr


def test_offline_sql_generation_produces_a_transactional_script(tmp_path: Path) -> None:
    result = _run_alembic(["upgrade", "head", "--sql"], tmp_path)
    assert result.returncode == 0, result.stderr
    assert "BEGIN;" in result.stdout
    assert "COMMIT;" in result.stdout


def test_revision_creation_renders_the_mako_template(tmp_path: Path) -> None:
    result = _run_alembic(["revision", "-m", "pytest scaffold check"], tmp_path)
    assert result.returncode == 0, result.stderr

    versions_dir = API_ROOT / "migrations" / "versions"
    generated = [p for p in versions_dir.glob("*_pytest_scaffold_check.py") if p.name != ".gitkeep"]
    assert len(generated) == 1
    try:
        content = generated[0].read_text(encoding="utf-8")
        assert "def upgrade() -> None:" in content
        assert "def downgrade() -> None:" in content
    finally:
        generated[0].unlink()  # this test creates a real file on disk — clean up after itself
