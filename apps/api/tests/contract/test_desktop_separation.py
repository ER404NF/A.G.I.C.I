"""ADR-0103: the program that answers requests cannot start programs, and cannot reach the one
that can. Stricter companions of ``test_m1_32_security_boundaries.py``, which stays as it is."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
API_FILES = sorted((SRC / "trading_platform").rglob("*.py"))
LAUNCHER_FILES = sorted((SRC / "agici_desktop").glob("*.py"))
STARTERS = {"Popen", "run", "call", "check_call", "check_output"}


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _dotted(node: ast.expr) -> str:
    return ast.unparse(node)


def test_nothing_in_the_api_package_names_the_launcher_in_code() -> None:
    """Imports, and any string that could be given to importlib. Docstrings may mention it."""

    assert API_FILES
    for path in API_FILES:
        tree = _tree(path)
        prose = {
            id(node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        }
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(alias.name for alias in node.names)]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names = [] if id(node) in prose else [node.value]
            assert not any("agici_desktop" in name for name in names), path


def test_creating_the_app_does_not_load_the_launcher() -> None:
    code = (
        "import sys, trading_platform.main\n"
        "print(sorted(m for m in sys.modules if m.startswith('agici_desktop')))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"


def test_only_one_launcher_module_starts_programs_and_never_through_a_shell() -> None:
    for path in LAUNCHER_FILES:
        for node in ast.walk(_tree(path)):
            if not isinstance(node, ast.Call):
                continue
            name = _dotted(node.func)
            assert name not in {"os.system", "os.popen", "os.startfile", "eval", "exec"}, path
            assert not name.startswith(("os.spawn", "os.exec")), path
            assert not any(keyword.arg == "shell" for keyword in node.keywords), path
            if name.startswith("subprocess.") and name.split(".")[1] in STARTERS:
                assert path.name == "processes.py", path


def test_every_program_is_started_with_a_list_not_a_command_line() -> None:
    calls = [
        node
        for node in ast.walk(_tree(SRC / "agici_desktop" / "processes.py"))
        if isinstance(node, ast.Call)
        and _dotted(node.func) in {f"subprocess.{name}" for name in STARTERS}
    ]
    assert len(calls) == 6
    for call in calls:
        first = call.args[0]
        assert isinstance(first, ast.List) or _dotted(first) in {"list(arguments)", "command"}


def test_the_launcher_reads_only_two_answers_of_the_api() -> None:
    """Whether it is healthy and whether an owner is missing. Neither becomes part of a command."""

    tree = _tree(SRC / "agici_desktop" / "app.py")
    asked = {
        ast.literal_eval(node.args[1])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _dotted(node.func) == "_ask_api"
    }
    assert asked == {"/health/ready", "/api/v1/setup/first-run"}


def test_the_restart_signal_is_an_exit_status_and_carries_nothing() -> None:
    source = (SRC / "trading_platform/api/routes/system_control.py").read_text(encoding="utf-8")
    calls = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and _dotted(node.func) == "request_restart"
    ]
    assert len(calls) == 1 and not calls[0].args and not calls[0].keywords
    from agici_desktop.api_server import RESTART_EXIT_CODE

    assert RESTART_EXIT_CODE == 75


@pytest.mark.skipif(sys.platform != "win32", reason="the launcher is for Windows")
def test_saved_keys_and_inherited_secrets_reach_no_command_or_environment(tmp_path: Path) -> None:
    from agici_desktop.layout import Data, Program
    from agici_desktop.settings import Ports, program_environment

    inherited = {
        "PATH": "kept",
        "TIINGO_API_KEY": "leak-1",
        "alpaca_api_secret_key": "leak-2",
        "PGPASSWORD": "leak-3",
        "PYTHONSTARTUP": "leak-4",
        "DESKTOP_MODE": "false",
        "postgres_host": "leak-5",
        "MARKET_DATA_COINBASE_ENABLED": "true",
    }
    program = Program(root=tmp_path, python=tmp_path / "python.exe")
    made = program_environment(inherited, program, Data(tmp_path), Ports(1111, 2222))
    assert "leak" not in " ".join(made.values())
    assert made["PATH"] == "kept" and made["DESKTOP_MODE"] == "true"
    assert made["MARKET_DATA_COINBASE_ENABLED"] == "false"
