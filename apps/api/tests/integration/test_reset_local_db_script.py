"""M1.24.3: local database reset must go through an explicit script
that requires visible confirmation before doing anything destructive,
unless ``-Yes`` is passed (the CI/test carve-out). This is
``scripts/reset-local-db.ps1``.

No PostgreSQL/Docker exists in this environment, so ``docker`` and
``uv`` are replaced with throwaway fake executables (batch files that
just log their own invocation and exit with a chosen code) placed
first on ``PATH``. This lets the script's actual confirmation/abort
control flow run for real as a subprocess — not merely be asserted by
reading the source — while never touching a real Docker daemon.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPT = REPO_ROOT / "scripts" / "reset-local-db.ps1"

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="reset-local-db.ps1 is a Windows script (M1.3 tree reserves only the .ps1 form)",
)


def _write_fake_exe(bin_dir: Path, name: str, log_file: Path, exit_code: int) -> None:
    (bin_dir / f"{name}.cmd").write_text(
        f'@echo {name} %* >> "{log_file}"\r\n@exit /b {exit_code}\r\n',
        encoding="utf-8",
    )


def _run(
    tmp_path: Path, args: list[str], stdin_text: str | None, docker_exit: int = 0, uv_exit: int = 0
):
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    log_file = tmp_path / "calls.log"
    _write_fake_exe(bin_dir, "docker", log_file, docker_exit)
    _write_fake_exe(bin_dir, "uv", log_file, uv_exit)

    env = dict(os.environ)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(REPO_ROOT),
    )
    calls = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
    return proc, calls


def test_script_exists_and_is_the_reserved_name() -> None:
    assert SCRIPT.is_file()


def test_declining_the_prompt_aborts_without_running_anything_destructive(tmp_path: Path) -> None:
    proc, calls = _run(tmp_path, [], stdin_text="not-reset\n")

    assert proc.returncode != 0
    assert "docker" not in calls
    assert "uv" not in calls
    assert "Aborted" in proc.stdout


def test_confirming_the_prompt_runs_the_full_reset_sequence(tmp_path: Path) -> None:
    proc, calls = _run(tmp_path, [], stdin_text="reset\n")

    assert proc.returncode == 0
    assert "docker" in calls
    assert "uv" in calls
    assert calls.index("docker") < calls.index("uv")  # docker steps happen before alembic


def test_yes_flag_skips_the_prompt_entirely(tmp_path: Path) -> None:
    proc, calls = _run(tmp_path, ["-Yes"], stdin_text=None)

    assert proc.returncode == 0
    assert "docker" in calls
    assert "uv" in calls


def test_a_failed_docker_command_stops_before_running_alembic(tmp_path: Path) -> None:
    proc, calls = _run(tmp_path, ["-Yes"], stdin_text=None, docker_exit=1)

    assert proc.returncode != 0
    assert "docker" in calls
    assert "uv" not in calls
