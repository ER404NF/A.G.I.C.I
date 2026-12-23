"""The launcher's parts (ADR-0103). The whole of it is proven by packaging/smoke.ps1."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("the launcher is for Windows", allow_module_level=True)

from agici_desktop import app, settings, win32
from agici_desktop.api_server import RESTART_EXIT_CODE, open_port
from agici_desktop.app import Instance, RestartLimit, Service
from agici_desktop.database import Database, prune_backups
from agici_desktop.errors import LauncherError
from agici_desktop.layout import Data, Program, find_data, find_program
from agici_desktop.logs import LineLog
from agici_desktop.plain_paths import PlainPaths
from agici_desktop.processes import Child, run_tool, stop_children

PYTHON = Path(sys.executable)


# -- layout and settings -------------------------------------------------------------------------
def test_folders_come_from_the_two_variables_or_the_usual_places(tmp_path: Path) -> None:
    assert find_program({"AGICI_HOME": str(tmp_path)}).root == tmp_path.resolve()
    assert find_data({"AGICI_DATA": str(tmp_path / "x y")}).root == (tmp_path / "x y").resolve()
    assert find_data({"LOCALAPPDATA": str(tmp_path)}).root == tmp_path / "AGICI"
    with pytest.raises(LauncherError):
        find_data({})


def test_a_missing_program_file_is_named(tmp_path: Path) -> None:
    with pytest.raises(LauncherError, match="install the app again"):
        Program(root=tmp_path, python=PYTHON).check()


def test_the_data_folder_is_made_once_and_never_overwritten(tmp_path: Path) -> None:
    data = Data(tmp_path / "Şükrü 日本" / "AGICI")
    data.root.parent.mkdir()
    settings.prepare_data_folder(data)
    password = data.database_password.read_text(encoding="utf-8")
    assert len(password) >= 32 and password != data.session_pepper.read_text(encoding="utf-8")
    data.settings_file.write_text("TIINGO_API_KEY=mine\n", encoding="utf-8")
    settings.prepare_data_folder(data)
    assert data.database_password.read_text(encoding="utf-8") == password
    assert data.settings_file.read_text(encoding="utf-8") == "TIINGO_API_KEY=mine\n"


def test_a_lost_database_password_is_not_replaced_by_a_useless_new_one(tmp_path: Path) -> None:
    data = Data(tmp_path)
    data.cluster.mkdir()
    with pytest.raises(LauncherError, match="password file is missing"):
        settings.prepare_data_folder(data)
    assert not data.database_password.exists()


@pytest.mark.parametrize("damaged", ["", "{", "[]", '{"api_port": 80, "database_port": 5000}'])
def test_a_damaged_ports_file_means_the_usual_ports(tmp_path: Path, damaged: str) -> None:
    path = tmp_path / "launcher.json"
    path.write_text(damaged, encoding="utf-8")
    assert settings.read_ports(path) == settings.Ports(47615, 47616)


def test_a_busy_port_is_replaced_and_the_choice_remembered(tmp_path: Path) -> None:
    data = Data(tmp_path)
    with open_port("127.0.0.1", 0) as taken:
        busy = taken.getsockname()[1]
        settings.remember_ports(data, settings.Ports(api=busy, database=busy))
        chosen = settings.choose_ports(data)
    assert busy not in (chosen.api, chosen.database) and chosen.api != chosen.database
    assert settings.read_ports(data.ports_file) == chosen


def test_no_second_program_can_share_the_apis_port() -> None:
    with open_port("127.0.0.1", 0) as listener:
        listener.listen()
        port = listener.getsockname()[1]
        assert win32.is_only_listener(os.getpid(), "127.0.0.1", port)
        assert not win32.is_only_listener(os.getpid() + 1, "127.0.0.1", port)
        with socket.socket() as other:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError):
                other.bind(("127.0.0.1", port))
        with pytest.raises(OSError):
            open_port("127.0.0.1", port)


def test_a_reset_request_holds_a_hash_and_an_end_but_not_the_token(tmp_path: Path) -> None:
    data = Data(tmp_path)
    data.secrets.mkdir()
    token = settings.allow_password_reset(data)
    text = data.reset_request.read_text(encoding="utf-8")
    assert token not in text and 0 < json.loads(text)["expires_at"] - time.time() <= 900
    settings.forbid_password_reset(data)
    settings.forbid_password_reset(data)
    assert not data.reset_request.exists()


# -- one copy ------------------------------------------------------------------------------------
def _elsewhere(work):  # type: ignore[no-untyped-def]
    """A mutex belongs to a thread, so another thread stands for another copy of the app."""

    result: list[object] = []
    thread = threading.Thread(target=lambda: result.append(work()))
    thread.start()
    thread.join(30)
    return result[0]


def test_a_second_copy_asks_the_first_to_show_itself(tmp_path: Path) -> None:
    data = Data(tmp_path / uuid.uuid4().hex)
    first, second = Instance(data), Instance(data)
    assert first.become_the_one()
    assert _elsewhere(second.become_the_one) is False
    assert first.wanted_again() and not first.wanted_again()
    other_folder = Instance(Data(tmp_path / uuid.uuid4().hex))
    assert _elsewhere(other_folder.become_the_one) is True
    first.release()


def test_quit_waits_for_the_running_copy_and_is_fine_without_one(tmp_path: Path) -> None:
    data = Data(tmp_path / uuid.uuid4().hex)
    first, second = Instance(data), Instance(data)
    assert second.ask_to_quit()
    assert first.become_the_one()
    asked = threading.Thread(target=second.ask_to_quit)
    asked.start()
    deadline = time.monotonic() + 10
    while not first.quit_requested.take():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert asked.is_alive()  # still waiting for the first to be done
    first.release()
    asked.join(10)
    assert not asked.is_alive()


# -- children ------------------------------------------------------------------------------------
def _child(tmp_path: Path, code: str) -> tuple[Child, LineLog]:
    log = LineLog(tmp_path / "child.log")
    command = [str(PYTHON), "-u", "-c", code]
    return Child("test", command, environment=os.environ, folder=tmp_path, log=log), log


def test_output_goes_to_the_log_and_the_exit_status_is_seen(tmp_path: Path) -> None:
    child, log = _child(tmp_path, "import sys; print('hello'); sys.exit(75)")
    assert child.wait(30) and child.exit_code() == RESTART_EXIT_CODE
    log.close()
    assert "hello" in (tmp_path / "child.log").read_text(encoding="utf-8")


def test_a_child_that_ignores_the_stop_signal_is_ended(tmp_path: Path) -> None:
    code = (
        "import signal, time\n"
        "signal.signal(signal.SIGBREAK, lambda *_: None)\n"
        "print('up')\n"
        "while True: time.sleep(0.1)"
    )
    child, log = _child(tmp_path, code)
    deadline = time.monotonic() + 30
    while not (tmp_path / "child.log").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    stop_children([child], python=PYTHON, seconds=1)
    assert child.exit_code() is not None
    log.close()


def test_a_tool_that_cannot_start_or_hangs_is_a_readable_error(tmp_path: Path) -> None:
    log = tmp_path / "setup.log"
    with pytest.raises(LauncherError, match="could not be started"):
        run_tool("x", [str(tmp_path / "no.exe")], log_file=log, seconds=5, environment=os.environ)
    hang = [str(PYTHON), "-c", "import time; time.sleep(60)"]
    with pytest.raises(LauncherError, match="did not finish"):
        run_tool("x", hang, log_file=log, seconds=0.5, environment=os.environ)


class _Ended:
    def __init__(self, code: int | None) -> None:
        self.code = code

    def exit_code(self) -> int | None:
        return self.code


def test_restarts_are_spaced_out_and_limited() -> None:
    limit = RestartLimit(most=3, window_seconds=100)
    assert [limit.next_delay(now) for now in (0, 1, 2, 3)] == [1, 2, 4, None]
    assert limit.next_delay(200) == 1  # a quiet spell is forgiven


@pytest.mark.parametrize("required", [True, False])
def test_a_program_that_keeps_ending_stops_the_app_only_if_needed(required: bool) -> None:
    starts: list[int] = []

    def start() -> Child:
        starts.append(1)
        return _Ended(1)  # type: ignore[return-value]

    service = Service("x", start, required=required)
    service.start()

    def run() -> None:
        for second in range(400):
            service.check(float(second))

    if required:
        with pytest.raises(LauncherError):
            run()
    else:
        run()
    assert service.gave_up and len(starts) == 6


def test_a_restart_request_is_not_counted_as_a_crash() -> None:
    service = Service("api", lambda: _Ended(75), required=True)  # type: ignore[arg-type,return-value]
    service.start()
    assert [service.check(float(n)) for n in range(20)] == [75] * 20


def test_killing_the_launcher_ends_its_children(tmp_path: Path) -> None:
    code = (
        "import subprocess, sys, time\n"
        "from agici_desktop.win32 import die_together\n"
        "job = die_together()\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(120)"
    )
    launcher = subprocess.Popen([str(PYTHON), "-c", code], stdout=subprocess.PIPE, text=True)
    assert launcher.stdout is not None
    child = win32.ProcessHandle.open(int(launcher.stdout.readline()))
    assert child is not None and child.is_running()
    launcher.kill()  # with a virtual environment this ends its small starter, whose job is ours too
    assert child.wait(15)
    child.close()
    launcher.wait(15)


# -- database ------------------------------------------------------------------------------------
def _database(tmp_path: Path) -> Database:
    data = Data(tmp_path)
    data.cluster.mkdir()
    return Database(Program(tmp_path, PYTHON), data, port=1, environment={})


@pytest.mark.parametrize("content", ["", "garbage\n", "4\n/data\n1000\n"])
def test_a_stale_lock_file_is_removed(tmp_path: Path, content: str) -> None:
    database = _database(tmp_path)
    lock = tmp_path / "postgres-data" / "postmaster.pid"
    lock.write_text(content, encoding="utf-8")
    database.clear_leftovers()
    assert not lock.exists()


def test_a_reused_process_number_is_never_taken_for_the_server(tmp_path: Path) -> None:
    """After a power cut the number may belong to any program: here, to this test."""

    database = _database(tmp_path)
    lock = tmp_path / "postgres-data" / "postmaster.pid"
    lock.write_text(f"{os.getpid()}\n/data\n{int(time.time())}\n", encoding="utf-8")
    database.clear_leftovers()  # would have stopped this very process
    assert not lock.exists() and not database.is_running()


@pytest.fixture
def no_short_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agici_desktop.plain_paths.short_path", lambda path: None)


def _paths(tmp_path: Path) -> tuple[PlainPaths, Path, Path]:
    program, data, base = tmp_path / "José", tmp_path / "ğ 日本", tmp_path / "base"
    for folder in (program, data / "postgres-data", base):
        folder.mkdir(parents=True)
    (data / "postgres-data" / "precious").write_text("x", "utf-8")
    return PlainPaths(program=program, data=data, base=base), data, base


def test_a_plain_or_short_name_needs_no_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths, data, base = _paths(tmp_path)
    assert paths.of(Path(r"C:\plain folder")) == r"C:\plain folder"
    monkeypatch.setattr("agici_desktop.plain_paths.short_path", lambda path: r"C:\JOS~1")
    assert paths.of(data) == r"C:\JOS~1"
    assert not list(base.iterdir())


def test_links_lead_to_the_folders_and_go_away_without_them(
    tmp_path: Path, no_short_names: None
) -> None:
    paths, data, base = _paths(tmp_path)
    plain = paths.of(data / "postgres-data")
    assert plain.isascii() and (Path(plain) / "precious").read_text("utf-8") == "x"
    assert Path(paths.of(tmp_path / "José")).samefile(tmp_path / "José")
    assert len(list(base.iterdir())) == 1  # one folder for both
    paths.remove_leftovers()
    assert Path(plain).is_dir()  # in use
    paths.close()
    assert not list(base.iterdir()) and not (data / "links.txt").exists()
    assert (data / "postgres-data" / "precious").exists()


def test_links_of_a_killed_launcher_are_removed_and_nothing_else(
    tmp_path: Path, no_short_names: None
) -> None:
    paths, data, base = _paths(tmp_path)
    paths.of(data)
    foreign = base / f"agici-{'0' * 32}"
    (foreign / "data").mkdir(parents=True)  # a real folder, not a link
    (foreign / "data" / "file").write_text("x", "utf-8")
    with (data / "links.txt").open("a", encoding="ascii") as record:
        record.write(f"{foreign.name}\n..\\x\n..\n")
    PlainPaths(program=tmp_path / "José", data=data, base=base).remove_leftovers()
    assert [p.name for p in base.iterdir()] == [foreign.name]
    assert (foreign / "data" / "file").exists()
    assert (data / "postgres-data" / "precious").exists()


def test_a_folder_that_cannot_be_linked_is_explained(
    tmp_path: Path, no_short_names: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths, data, base = _paths(tmp_path)

    def refuse(*_: object) -> None:
        raise PermissionError(5, "no")

    monkeypatch.setattr("_winapi.CreateJunction", refuse)
    with pytest.raises(LauncherError, match="letters in its name"):
        paths.of(data)
    assert not list(base.iterdir())


def test_only_our_own_old_backups_are_removed(tmp_path: Path) -> None:
    names = [f"agici-a1c3e5f7003{n}-2026120{n}-120000.dump" for n in range(1, 6)]
    for name in [*names, "my-own-copy.dump", "agici-a1-20261201-120000.partial"]:
        (tmp_path / name).touch()
    prune_backups(tmp_path)
    left = {path.name for path in tmp_path.iterdir()}
    assert left == {*names[2:], "my-own-copy.dump", "agici-a1-20261201-120000.partial"}


# -- the whole command ---------------------------------------------------------------------------
def test_a_failure_names_the_log_and_ends_with_status_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AGICI_HOME", str(tmp_path / "program"))
    monkeypatch.setenv("AGICI_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(win32, "die_together", lambda: 0)  # not this test process
    assert app.main(["--no-window"]) == 1
    said = capsys.readouterr().err
    assert "program file is missing" in said and str(tmp_path / "data/logs/launcher.log") in said


def test_the_reset_needs_a_window() -> None:
    with pytest.raises(SystemExit):
        app.main(["--reset-password", "--no-window"])


def test_a_backup_leaves_out_exactly_the_live_price_tables() -> None:
    import trading_platform.db.models  # noqa: F401 - registers every table
    from agici_desktop.database import _LIVE_PRICE_TABLES
    from trading_platform.db.base import Base

    tables = Base.metadata.tables
    assert set(_LIVE_PRICE_TABLES) == {n for n in tables if n.startswith("latest_market_")}
    for table in tables.values():  # nothing may point at rows a restored backup would not have
        for key in table.foreign_keys:
            assert key.column.table.name not in _LIVE_PRICE_TABLES
