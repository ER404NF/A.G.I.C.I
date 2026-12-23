"""The launcher's run from start to finish. See ``agici_desktop/__init__.py``."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import logging
import os
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from agici_desktop import win32
from agici_desktop.api_server import RESTART_EXIT_CODE
from agici_desktop.database import Database
from agici_desktop.errors import LauncherError
from agici_desktop.layout import Data, Program, current_layout
from agici_desktop.logs import LineLog, configure_launcher_log, rotate_when_full
from agici_desktop.processes import PYTHON_FLAGS, Child, run_tool, stop_children
from agici_desktop.settings import (
    HOST,
    Ports,
    allow_password_reset,
    choose_ports,
    clean_environment,
    forbid_password_reset,
    owner_token,
    prepare_data_folder,
    program_environment,
    read_ports,
)
from agici_desktop.window import TITLE, AppWindow, add_window, open_window

logger = logging.getLogger(__name__)

_READY_SECONDS = 300  # a slow disk and a virus scanner on the very first start
_NEWS_SYNC_SECONDS = 180
_STOP_SECONDS = 20
_TICK_SECONDS = 0.25
_START_ATTEMPTS = 3
_OTHER_COPY_SECONDS = 120


class Quit(Exception):
    """Somebody asked for the end while the app was still starting."""


# -- one copy per data folder --------------------------------------------------------------------
class Instance:
    """The names two copies of the launcher for the same data folder share."""

    def __init__(self, data: Data) -> None:
        identity = hashlib.sha256(str(data.root).casefold().encode()).hexdigest()[:32]
        prefix = f"Global\\AGICI-{identity}"
        self._mutex = win32.NamedMutex(f"{prefix}-running")
        self.open_requested = win32.NamedEvent(f"{prefix}-open")
        self.quit_requested = win32.NamedEvent(f"{prefix}-quit")
        self.stopping = win32.NamedEvent(f"{prefix}-stopping", sticky=True)

    def become_the_one(self) -> bool:
        """True: this copy runs the app. False: another does, and it was asked to show itself.
        A copy that is just stopping is waited for."""

        deadline = time.monotonic() + _OTHER_COPY_SECONDS
        while not self._mutex.acquire(0.25):
            if not self.stopping.take():
                win32.let_others_come_forward()
                self.open_requested.set()
                return False
            if time.monotonic() > deadline:
                raise LauncherError("The app is still closing. Wait a minute and try again.")
        # whatever was asked of the copy before this one is over
        for event in (self.stopping, self.open_requested, self.quit_requested):
            event.clear()
        return True

    def ask_to_quit(self) -> bool:
        """True when no copy runs any more."""

        if self._mutex.acquire():
            self._mutex.release()
            return True
        self.quit_requested.set()
        if not self._mutex.acquire(_OTHER_COPY_SECONDS):
            return False
        self._mutex.release()
        return True

    def release(self) -> None:
        self._mutex.release()

    def wanted_again(self) -> bool:
        """Somebody opened the app at the very moment its window was closing."""

        if not self.open_requested.take():
            return False
        self.stopping.clear()
        return True

    def close(self) -> None:
        self._mutex.close()
        for event in (self.open_requested, self.quit_requested, self.stopping):
            event.close()


# -- programs that are started again when they end -----------------------------------------------
@dataclass
class RestartLimit:
    """At most ``most`` restarts in ``window_seconds``, each waiting longer than the last."""

    most: int = 5
    window_seconds: float = 600
    _times: deque[float] = field(default_factory=deque)

    def next_delay(self, now: float) -> float | None:
        """Seconds to wait before the next start, or None: give up."""

        while self._times and now - self._times[0] > self.window_seconds:
            self._times.popleft()
        if len(self._times) >= self.most:
            return None
        self._times.append(now)
        return float(min(2 ** (len(self._times) - 1), 30))


class Service:
    def __init__(self, name: str, start: Callable[[], Child], *, required: bool) -> None:
        self.name = name
        self.required = required
        self.child: Child | None = None
        self._start = start
        self._limit = RestartLimit()
        self._start_at: float | None = None
        self.gave_up = False

    def start(self) -> None:
        self._start_at = None
        self.child = self._start()

    def check(self, now: float) -> int | None:
        """Restart the program if it ended. Its exit status at the moment that is noticed."""

        if self.gave_up:
            return None
        if self._start_at is not None:
            if now >= self._start_at:
                self.start()
            return None
        code = self.child.exit_code() if self.child is not None else None
        if code is None or code == RESTART_EXIT_CODE:
            return code
        delay = self._limit.next_delay(now)
        if delay is None:
            self.gave_up = True
            logger.error("%s keeps ending (exit status %s): not started again", self.name, code)
            if self.required:
                raise LauncherError("A part of the app keeps stopping.")
        else:
            logger.warning("%s ended (exit status %s): again in %.0f s", self.name, code, delay)
            self._start_at = now + delay
        return code


def _ask_api(port: int, path: str) -> dict[str, object] | None:
    """The answer of the API on this computer, or None for anything but a good one."""

    connection = http.client.HTTPConnection(HOST, port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read()
        if response.status != http.client.OK:
            return None
        answer = json.loads(body)
        return answer if isinstance(answer, dict) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()


# -- the app -------------------------------------------------------------------------------------
class Desktop:
    def __init__(
        self,
        program: Program,
        data: Data,
        instance: Instance,
        *,
        window: bool,
        reset_token: str | None = None,
    ) -> None:
        self._reset_token = reset_token
        self._notice: win32.Notice | None = None
        self._program = program
        self._data = data
        self._instance = instance
        self._wants_window = window
        self._window: AppWindow | None = None
        self._database: Database | None = None
        self._database_limit = RestartLimit(most=3)
        self._services: list[Service] = []
        self._logs: dict[str, LineLog] = {}
        self._token, self._token_hash = owner_token()
        self._ports = Ports(0, 0)

    # -- running -------------------------------------------------------------------------------
    def run(self) -> bool:
        """True when the user closed the window, False when the app was told to quit."""

        try:
            if self._wants_window:
                self._notice = win32.Notice(
                    TITLE, "A.G.I.C.I. is starting.\nThe first start can take a few minutes."
                )
            self._start()
            return self._watch()
        except Quit:
            logger.info("asked to quit while starting")
            return False
        finally:
            self._instance.stopping.set()
            self._stop()

    def _stop_if_asked(self) -> None:
        if self._instance.quit_requested.take():
            raise Quit

    def _start(self) -> None:
        self._program.check()
        self._ports = choose_ports(self._data)
        database = self._start_database()
        self._stop_if_asked()
        database.ensure_database()
        database.migrate(self._environment())
        self._stop_if_asked()

        python = [str(self._program.python), *PYTHON_FLAGS, "-m"]
        self._add_service("API", "api", [*python, "agici_desktop.api_server"], required=True)
        self._start_api()
        self._add_service("worker", "worker", [*python, "trading_platform.cli", "worker"]).start()
        if self._wants_window:
            self._window = open_window(self._url(), self._data.window / "edge")
            self._close_notice()
        logger.info("ready at http://%s:%s", HOST, self._ports.api)
        self._start_news(python)

    def _start_news(self, python: list[str]) -> None:
        """News is an extra: whatever goes wrong here is written down and the app goes on."""

        news = [*python, "trading_platform.cli", "news"]
        try:
            status = run_tool(
                "news sources",
                [*news, "sources", "sync"],
                log_file=self._data.logs / "setup.log",
                seconds=_NEWS_SYNC_SECONDS,
                environment=self._environment(),
                folder=self._data.root,
            )
        except LauncherError as exc:
            logger.error("%s", exc)
            return
        if status != 0:
            logger.error("the news sources were not loaded (exit status %s): no news", status)
            return
        self._add_service("news collector", "news", [*news, "watch"]).start()

    def _close_notice(self) -> None:
        if self._notice is not None:
            self._notice.close()
            self._notice = None

    def _start_database(self) -> Database:
        database = Database(
            self._program,
            self._data,
            port=self._ports.database,
            environment=clean_environment(os.environ),
        )
        self._database = database
        if not database.exists:
            database.create()
        for attempt in range(_START_ATTEMPTS):
            if database.start():
                return database
            self._stop_if_asked()
            if attempt + 1 < _START_ATTEMPTS:  # another program may have taken the port just now
                time.sleep(1)
                self._ports = choose_ports(self._data)
                database.port = self._ports.database
        raise LauncherError("The database did not start.")

    def _environment(self) -> dict[str, str]:
        return program_environment(os.environ, self._program, self._data, self._ports)

    def _add_service(
        self, name: str, log_name: str, command: list[str], *, required: bool = False
    ) -> Service:
        log = LineLog(self._data.logs / f"{log_name}.log")
        self._logs[name] = log

        def start() -> Child:
            environment = self._environment()
            if required:  # only the API checks the one-time token
                environment["DESKTOP_OWNER_TOKEN_SHA256"] = self._token_hash
            return Child(name, command, environment=environment, folder=self._data.root, log=log)

        service = Service(name, start, required=required)
        self._services.append(service)
        return service

    def _start_api(self) -> None:
        api = self._services[0]
        for attempt in range(_START_ATTEMPTS):
            api.start()
            if self._wait_until_ready(api):
                return
            if attempt + 1 < _START_ATTEMPTS:
                # only the page's port changes: the database already runs on its own
                self._ports = replace(choose_ports(self._data), database=self._ports.database)
        raise LauncherError("The app did not start.")

    def _wait_until_ready(self, api: Service) -> bool:
        """False when the program ended. Its health is asked for, never assumed, and only once
        it is the one that answers on the port: another copy of the app may be healthy there."""

        deadline = time.monotonic() + _READY_SECONDS
        while time.monotonic() < deadline:
            self._stop_if_asked()
            if api.child is None or api.child.exit_code() is not None:
                return False
            mine = win32.is_only_listener(api.child.pid, HOST, self._ports.api)
            if mine and _ask_api(self._ports.api, "/health/ready") is not None:
                return True
            time.sleep(_TICK_SECONDS)
        raise LauncherError("The app started but did not become ready.")

    def _url(self) -> str:
        first_run = _ask_api(self._ports.api, "/api/v1/setup/first-run")
        base = f"http://{HOST}:{self._ports.api}"
        if first_run is not None and first_run.get("owner_required") is True:
            # after "#": the browser never sends this part to any server, so it is in no log
            return f"{base}/setup#token={self._token}"
        if self._reset_token is not None:
            return f"{base}/setup#reset={self._reset_token}"
        return f"{base}/"

    # -- while it runs ---------------------------------------------------------------------------
    def _watch(self) -> bool:
        while True:
            time.sleep(_TICK_SECONDS)
            if self._instance.quit_requested.take():
                logger.info("asked to quit")
                return False
            if self._window is not None and not self._window.is_open():
                logger.info("the window was closed")
                return True
            if self._instance.open_requested.take() and self._window is not None:
                self._window.show()
            self._check_database()
            for service in self._services:
                if service.check(time.monotonic()) == RESTART_EXIT_CODE:
                    self._restart()
                    break

    def _check_database(self) -> None:
        database = self._database
        if database is None or database.is_running():
            return
        delay = self._database_limit.next_delay(time.monotonic())
        logger.error("the database stopped by itself")
        if delay is None:
            raise LauncherError("The database keeps stopping.")
        time.sleep(delay)
        if not database.start():
            raise LauncherError("The database stopped and could not be started again.")

    def _restart(self) -> None:
        """The owner pressed "restart" in the app: every program reads its settings again."""

        logger.info("restarting the app's programs")
        self._stop_services()
        for service in self._services:
            service.gave_up = False
            service.start()

    # -- the end ---------------------------------------------------------------------------------
    def _stop_services(self) -> None:
        children = [service.child for service in self._services if service.child is not None]
        stop_children(children, python=self._program.python, seconds=_STOP_SECONDS)

    def _stop(self) -> None:
        """Everything that uses the database first, the database last; one failure does not keep
        the rest from being stopped."""

        for step in (
            self._close_notice,
            self._close_window,
            lambda: forbid_password_reset(self._data),
            self._stop_services,
            self._stop_database,
        ):
            try:
                step()
            except Exception:
                logger.exception("a part did not stop cleanly")
        for log in self._logs.values():
            log.close()
        logger.info("stopped")

    def _close_window(self) -> None:
        if self._window is not None:
            self._window.close()

    def _stop_database(self) -> None:
        if self._database is not None:
            self._database.close()


def _reset_in_running_app(data: Data) -> None:
    token = allow_password_reset(data)
    port = read_ports(data.ports_file).api
    deadline = time.monotonic() + _READY_SECONDS
    while _ask_api(port, "/health/ready") is None:
        if time.monotonic() > deadline:
            raise LauncherError("The app is running but does not answer. Close it and try again.")
        time.sleep(1)
        port = read_ports(data.ports_file).api  # it may just be starting on another port
    add_window(f"http://{HOST}:{port}/setup#reset={token}", data.window / "edge")


def _report(message: str, log: Path | None, *, dialog: bool) -> None:
    text = message if log is None else f"{message}\n\nDetails are in:\n{log}"
    if dialog:
        win32.show_error(TITLE, text)
    elif sys.stderr is not None:
        print(f"error: {text}", file=sys.stderr)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agici_desktop", description="Start A.G.I.C.I.")
    parser.add_argument("--quit", action="store_true", help="Stop the running copy and wait.")
    parser.add_argument(
        "--no-window",
        action="store_true",
        help="Run without a window or message boxes until --quit (for tests and the installer).",
    )
    parser.add_argument(
        "--reset-password",
        action="store_true",
        help="Open the app where a forgotten password can be replaced.",
    )
    options = parser.parse_args(arguments)
    if options.reset_password and (options.quit or options.no_window):
        parser.error("--reset-password needs the app's window")
    dialog = not (options.no_window or options.quit)
    log: Path | None = None
    try:
        program, data = current_layout()
        instance = Instance(data)
        if options.quit:
            if instance.ask_to_quit():
                return 0
            raise LauncherError("The app did not stop in time.")
        if not instance.become_the_one():
            if options.reset_password:
                _reset_in_running_app(data)
            return 0
        prepare_data_folder(data)
        log = data.logs / "launcher.log"
        configure_launcher_log(log)
        for name in ("setup.log", "postgres-start.log"):
            rotate_when_full(data.logs / name)
        job = win32.die_together()
        logger.info("starting (program %s, data %s, job %s)", program.root, data.root, job)
        forbid_password_reset(data)  # one left over from an earlier run
        token = allow_password_reset(data) if options.reset_password else None
        window = not options.no_window
        while Desktop(program, data, instance, window=window, reset_token=token).run():
            if not instance.wanted_again():
                break
            token = None
        instance.release()
        return 0
    except LauncherError as exc:
        logger.error("%s", exc)
        _report(str(exc), log, dialog=dialog)
        return 1
    except Exception as exc:  # noqa: BLE001 - the user must never see nothing at all
        logger.exception("unexpected error")
        _report(
            f"The app stopped because of an unexpected error ({type(exc).__name__}).",
            log,
            dialog=dialog,
        )
        return 1
