"""Where the installed program and the user's data are (docs/release/RELEASE-PLAN.md)."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from agici_desktop.errors import LauncherError


@dataclass(frozen=True)
class Program:
    """Read-only files, replaced by an update."""

    root: Path
    python: Path

    @property
    def postgres_bin(self) -> Path:
        return self.root / "runtime" / "pgsql" / "bin"

    @property
    def app(self) -> Path:
        return self.root / "app"

    @property
    def web(self) -> Path:
        return self.app / "web"

    @property
    def migrations(self) -> Path:
        return self.app / "migrations"

    @property
    def alembic_ini(self) -> Path:
        return self.app / "alembic.ini"

    @property
    def source_config(self) -> Path:
        return self.app / "config" / "data_sources.yaml"

    def check(self) -> None:
        needed = (
            self.python,
            self.postgres_bin / "postgres.exe",
            self.web / "index.html",
            self.alembic_ini,
            self.source_config,
        )
        for path in needed:
            if not path.is_file():
                raise LauncherError(
                    f"A program file is missing: {path}\nPlease install the app again."
                )


@dataclass(frozen=True)
class Data:
    """The user's own folder."""

    root: Path

    @property
    def settings_file(self) -> Path:
        return self.root / "settings.env"

    @property
    def ports_file(self) -> Path:
        return self.root / "launcher.json"

    @property
    def secrets(self) -> Path:
        return self.root / "secrets"

    @property
    def database_password(self) -> Path:
        return self.secrets / "database_password"

    @property
    def session_pepper(self) -> Path:
        return self.secrets / "session_pepper"

    @property
    def reset_request(self) -> Path:
        return self.secrets / "password_reset.json"

    @property
    def cluster(self) -> Path:
        return self.root / "postgres-data"

    @property
    def app_data(self) -> Path:
        return self.root / "data"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    @property
    def window(self) -> Path:
        return self.root / "window"


def _python_with_console(executable: Path) -> Path:
    """``python.exe`` beside ``pythonw.exe``: a child needs standard streams for its log."""

    return executable.with_name("python.exe")


def find_program(environ: Mapping[str, str]) -> Program:
    executable = Path(sys.executable)
    home = environ.get("AGICI_HOME", "").strip()
    # <root>\runtime\python\pythonw.exe
    root = Path(home).resolve() if home else executable.resolve().parents[2]
    return Program(root=root, python=_python_with_console(executable))


def find_data(environ: Mapping[str, str]) -> Data:
    chosen = environ.get("AGICI_DATA", "").strip()
    if chosen:
        return Data(Path(chosen).resolve())
    local = environ.get("LOCALAPPDATA", "").strip()
    if not local:
        raise LauncherError("Windows did not say where your app data folder is (LOCALAPPDATA).")
    return Data(Path(local) / "AGICI")


def current_layout() -> tuple[Program, Data]:
    return find_program(os.environ), find_data(os.environ)
