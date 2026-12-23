"""The app window: Microsoft Edge without its toolbars, or the user's default browser."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Protocol

from agici_desktop import win32
from agici_desktop.processes import open_default_browser, start_window

assert sys.platform == "win32"  # noqa: S101 - tells mypy the rest is Windows only

logger = logging.getLogger(__name__)

TITLE = "A.G.I.C.I."
_FIRST_WINDOW_SECONDS = 20
_GONE_SECONDS = 2


class AppWindow(Protocol):
    def is_open(self) -> bool: ...

    def show(self) -> None: ...

    def close(self) -> None: ...


def find_edge() -> Path | None:
    import winreg

    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            candidate = Path(winreg.QueryValue(hive, key).strip('"'))
        except OSError:
            continue
        if candidate.is_file():
            return candidate
    for variable in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(variable)
        if base:
            candidate = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if candidate.is_file():
                return candidate
    return None


class EdgeWindow:
    """Its own profile folder makes this a separate Edge: it shares nothing with the user's
    browsing, and its process lives exactly as long as its windows."""

    def __init__(self, edge: Path, profile: Path, url: str) -> None:
        self._process: subprocess.Popen[bytes] = start_window(
            [
                str(edge),
                f"--app={url}",
                f"--user-data-dir={profile}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-mode",
                "--disable-sync",
                "--window-size=1440,900",
            ]
        )
        self._last_seen: float | None = None

    def wait_until_shown(self) -> bool:
        deadline = time.monotonic() + _FIRST_WINDOW_SECONDS
        while time.monotonic() < deadline and self._process.poll() is None:
            if win32.visible_windows(self._process.pid):
                self._last_seen = time.monotonic()
                return True
            time.sleep(0.1)
        return False

    def is_open(self) -> bool:
        if self._process.poll() is not None:
            return False
        now = time.monotonic()
        if win32.visible_windows(self._process.pid):
            self._last_seen = now
        return self._last_seen is not None and now - self._last_seen < _GONE_SECONDS

    def show(self) -> None:
        for window in win32.visible_windows(self._process.pid)[:1]:
            win32.bring_to_front(window)

    def close(self) -> None:
        if self._process.poll() is not None:
            return
        for window in win32.visible_windows(self._process.pid):
            win32.close_window(window)
        try:
            self._process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._process.kill()


def rundll32() -> Path:
    return Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "rundll32.exe"


class BrowserTab:
    """A tab in the user's own browser. Closing it cannot be noticed, so a small message box stands
    for the app: it stays until the user presses OK, and that quits."""

    def __init__(self, url: str) -> None:
        self._url = url
        self.show()
        self._box = threading.Thread(target=self._wait_for_ok, daemon=True)
        self._box.start()

    def _wait_for_ok(self) -> None:
        win32.show_information(
            TITLE,
            "A.G.I.C.I. is running in your browser.\n\n"
            f"Its address is {self._url.partition('#')[0]}\n\n"
            "Leave this message open while you use it. Press OK to quit the app.",
        )

    def is_open(self) -> bool:
        return self._box.is_alive()

    def show(self) -> None:
        open_default_browser(rundll32(), self._url)

    def close(self) -> None:
        return  # the box ends with this process


def add_window(url: str, profile: Path) -> None:
    """One more window for the copy that already runs: Edge hands it to that copy's process."""

    edge = find_edge()
    if edge is not None:
        EdgeWindow(edge, profile, url)
    else:
        open_default_browser(rundll32(), url)


def open_window(url: str, profile: Path) -> AppWindow:
    edge = find_edge()
    if edge is not None:
        try:
            window = EdgeWindow(edge, profile, url)
            if window.wait_until_shown():
                return window
            window.close()
        except OSError:
            logger.exception("Microsoft Edge did not start")
    logger.warning("using the default browser instead of a window")
    return BrowserTab(url)
