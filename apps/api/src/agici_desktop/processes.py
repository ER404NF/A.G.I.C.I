"""The only module that starts programs.

Every caller passes a list of arguments (never a line for a shell) made from the install layout
and values the launcher chose itself. Nothing from the API, from a saved key or from the network
gets here.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from agici_desktop.errors import LauncherError
from agici_desktop.logs import LineLog

assert sys.platform == "win32"  # noqa: S101 - tells mypy the rest is Windows only

logger = logging.getLogger(__name__)

# -I: ignore PYTHON* variables, the user's own packages and the current folder
PYTHON_FLAGS = ("-I", "-B", "-u", "-X", "utf8")


class Child:
    """A long-running program without a window; its output goes to its own log."""

    def __init__(
        self,
        name: str,
        arguments: Sequence[str],
        *,
        environment: Mapping[str, str],
        folder: Path,
        log: LineLog,
    ) -> None:
        self.name = name
        self._process = subprocess.Popen(  # noqa: S603 - fixed argument list, no shell
            list(arguments),
            env=dict(environment),
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            # a hidden console of its own, and a group of its own, so it can be asked to stop
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        self._reader = threading.Thread(target=self._copy_output, args=(log,), daemon=True)
        self._reader.start()
        logger.info("started %s (process %s)", name, self._process.pid)

    def _copy_output(self, log: LineLog) -> None:
        stream = self._process.stdout
        if stream is None:
            return
        for raw in stream:
            log.write(raw.decode("utf-8", errors="replace"))

    @property
    def pid(self) -> int:
        return self._process.pid

    def exit_code(self) -> int | None:
        return self._process.poll()

    def wait(self, seconds: float) -> bool:
        try:
            self._process.wait(timeout=max(seconds, 0))
        except subprocess.TimeoutExpired:
            return False
        self._reader.join(timeout=2)
        return True

    def kill(self) -> None:
        self._process.kill()


def stop_children(children: Sequence[Child], *, python: Path, seconds: float) -> None:
    """Ask all of them to finish at once, wait together, then end whoever is left."""

    running = [child for child in children if child.exit_code() is None]
    if not running:
        return
    try:
        subprocess.run(  # noqa: S603 - fixed argument list (our own module and process numbers)
            [
                str(python),
                *PYTHON_FLAGS,
                "-m",
                "agici_desktop.stop_signal",
                *(str(child.pid) for child in running),
            ],
            check=False,
            timeout=15,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.exception("could not ask the programs to stop")
    deadline = time.monotonic() + seconds
    for child in running:
        if child.wait(deadline - time.monotonic()):
            logger.info("%s stopped", child.name)
        else:
            logger.warning("%s did not stop in time and was ended", child.name)
            child.kill()
            child.wait(5)


def run_tool(
    name: str,
    arguments: Sequence[str],
    *,
    log_file: Path,
    seconds: float,
    environment: Mapping[str, str],
    folder: Path | None = None,
) -> int:
    """Run a program to its end with its output appended to ``log_file``; its exit status.

    The output goes to a file and not a pipe: pg_ctl leaves the server running with the same
    output handle, and reading a pipe would wait for the server to end."""

    logger.info("running %s", name)
    with log_file.open("ab") as output:
        output.write(f"--- {name}\n".encode())
        output.flush()
        try:
            finished = subprocess.run(  # noqa: S603 - fixed argument list, no shell
                list(arguments),
                check=False,
                timeout=seconds,
                env=dict(environment),
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise LauncherError(f"{name} did not finish in time.") from exc
        except OSError as exc:
            raise LauncherError(f"{name} could not be started: {exc.strerror}") from exc
    return finished.returncode


def start_window(arguments: Sequence[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603 - fixed argument list, no shell
        list(arguments),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def open_default_browser(rundll32: Path, url: str) -> None:
    """Outside our job, because it is the user's own browser and must outlive this program."""

    command = [str(rundll32), "url.dll,FileProtocolHandler", url]
    try:
        subprocess.Popen(  # noqa: S603 - fixed argument list; the address is this app's own
            command, creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB
        )
    except OSError:  # an outer job that allows no exceptions
        subprocess.Popen(command)  # noqa: S603 - as above
