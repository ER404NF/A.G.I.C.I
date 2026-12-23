"""The bundled PostgreSQL: create, start, back up, migrate, stop."""

from __future__ import annotations

import logging
import re
import shutil
import sys
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

import psycopg

from agici_desktop.errors import LauncherError
from agici_desktop.layout import Data, Program
from agici_desktop.plain_paths import PlainPaths
from agici_desktop.processes import PYTHON_FLAGS, run_tool
from agici_desktop.settings import DATABASE_NAME, DATABASE_USER, HOST
from agici_desktop.win32 import ProcessHandle

assert sys.platform == "win32"  # noqa: S101 - tells mypy the rest is Windows only

logger = logging.getLogger(__name__)

BACKUPS_KEPT = 3
_BACKUP_NAME = re.compile(r"agici-[0-9a-z_]+-\d{8}-\d{6}\.dump")
_CREATE_SECONDS = 300
_START_SECONDS = 300  # after a power cut the server first repairs itself
_STOP_SECONDS = 60
_MIGRATE_SECONDS = 1800
_START_TIME_TOLERANCE_SECONDS = 10
_SERVER_SETTINGS = """
# --- A.G.I.C.I. ---
listen_addresses = '127.0.0.1'
logging_collector = on
log_directory = '../logs'
log_filename = 'database-%a.log'
log_rotation_age = 1d
log_rotation_size = 0
log_truncate_on_rotation = on
"""


# Only the newest live price of each instrument. They fill again by themselves, and the terms of a
# price source may forbid keeping copies (Tiingo), so a backup has the tables but not their rows.
_LIVE_PRICE_TABLES = ("latest_market_quotes", "latest_market_trades", "latest_market_bars")


class Database:
    def __init__(
        self, program: Program, data: Data, *, port: int, environment: Mapping[str, str]
    ) -> None:
        self._program = program
        self._data = data
        self.port = port
        self._environment = dict(environment)
        self._server: ProcessHandle | None = None
        self._paths = PlainPaths(program=program.root, data=data.root)

    # -- helpers -------------------------------------------------------------------------------
    @property
    def _setup_log(self) -> Path:
        return self._data.logs / "setup.log"

    def _tool(self, name: str) -> str:
        return str(Path(self._paths.of(self._program.postgres_bin)) / f"{name}.exe")

    def _password(self) -> str:
        return self._data.database_password.read_text(encoding="utf-8").strip()

    def _connect(self, database: str) -> psycopg.Connection[tuple[object, ...]]:
        return psycopg.connect(
            host=HOST,
            port=self.port,
            user=DATABASE_USER,
            password=self._password(),
            dbname=database,
            connect_timeout=10,
            autocommit=True,
        )

    # -- create --------------------------------------------------------------------------------
    @property
    def exists(self) -> bool:
        return self._data.cluster.is_dir()

    def create(self) -> None:
        """Built beside its final place and moved there when complete, so an interrupted first run
        starts over instead of leaving half a database."""

        unfinished = self._data.cluster.with_name("postgres-data.new")
        if unfinished.exists():
            shutil.rmtree(unfinished)
        unfinished.mkdir()
        status = run_tool(
            "initdb",
            [
                self._tool("initdb"),
                "-D",
                self._paths.of(unfinished),
                "-U",
                DATABASE_USER,
                f"--pwfile={self._paths.of(self._data.database_password)}",
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                "--locale=C",
            ],
            log_file=self._setup_log,
            seconds=_CREATE_SECONDS,
            environment=self._environment,
        )
        if status != 0:
            raise LauncherError("The database could not be created.")
        with (unfinished / "postgresql.conf").open("a", encoding="utf-8", newline="\n") as config:
            config.write(_SERVER_SETTINGS)
        _move(unfinished, self._data.cluster)

    # -- start and stop ------------------------------------------------------------------------
    def _recorded_server(self) -> tuple[ProcessHandle | None, bool]:
        """``(our running server, a lock file exists)`` from ``postmaster.pid``.

        After a power cut the file is still there and its process number may now belong to any
        program. It is ours only if that program is this app's postgres.exe AND it started when
        the file says it did."""

        lock_file = self._data.cluster / "postmaster.pid"
        try:
            lines = lock_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return None, False
        try:
            pid, started_at = int(lines[0]), int(lines[2])
        except (IndexError, ValueError):
            return None, True
        process = ProcessHandle.open(pid)
        if process is None:
            return None, True
        same_program = _same_file(process.image, self._program.postgres_bin / "postgres.exe")
        same_start = abs(process.started_at - started_at) <= _START_TIME_TOLERANCE_SECONDS
        if same_program and same_start:
            return process, True
        process.close()
        return None, True

    def clear_leftovers(self) -> None:
        """Before a start: stop a server a killed launcher left behind, or remove its lock file."""

        server, locked = self._recorded_server()
        if server is not None:
            logger.warning("a database server from an earlier run is still there: stopping it")
            self._server = server
            self.stop()
        elif locked:
            logger.warning("removing the lock file of a database server that no longer runs")
            (self._data.cluster / "postmaster.pid").unlink(missing_ok=True)

    def start(self) -> bool:
        """False when the server did not come up (the caller may try another port)."""

        self.clear_leftovers()
        self._paths.remove_leftovers()
        log_folder = self._paths.of(self._data.logs)
        status = run_tool(
            "database start",
            [
                self._tool("pg_ctl"),
                "start",
                "-D",
                self._paths.of(self._data.cluster),
                "-l",
                str(Path(log_folder) / "postgres-start.log"),
                "-o",
                f"-p {self.port}",
                "-w",
                "-t",
                str(_START_SECONDS),
            ],
            log_file=self._setup_log,
            seconds=_START_SECONDS + 30,
            environment=self._environment,
        )
        if status != 0:
            return False
        self._server, _ = self._recorded_server()
        return self._server is not None

    def is_running(self) -> bool:
        return self._server is not None and self._server.is_running()

    def stop(self) -> None:
        if self._server is None:
            return
        if self._server.is_running():
            run_tool(
                "database stop",
                [
                    self._tool("pg_ctl"),
                    "stop",
                    "-D",
                    self._paths.of(self._data.cluster),
                    "-m",
                    "fast",
                    "-w",
                    "-t",
                    str(_STOP_SECONDS),
                ],
                log_file=self._setup_log,
                seconds=_STOP_SECONDS + 30,
                environment=self._environment,
            )
        # pg_ctl returns when the lock file is gone, a moment before the process is
        if not self._server.wait(10):
            logger.error("the database did not stop in time; it repairs itself at the next start")
        else:
            logger.info("database stopped")
        self._server.close()
        self._server = None

    def close(self) -> None:
        """The last call: stop, then take away what only the server needed."""

        self.stop()
        if self._recorded_server()[0] is None:
            self._paths.close()

    # -- content -------------------------------------------------------------------------------
    def ensure_database(self) -> None:
        with self._connect("postgres") as connection:
            found = connection.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (DATABASE_NAME,)
            ).fetchone()
            if found is None:
                connection.execute(f"CREATE DATABASE {DATABASE_NAME}")

    def _applied_revision(self) -> str | None:
        with self._connect(DATABASE_NAME) as connection:
            table = connection.execute("SELECT to_regclass('public.alembic_version')").fetchone()
            if table is None or table[0] is None:
                return None
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            return str(row[0]) if row else None

    def migrate(self, environment: Mapping[str, str]) -> None:
        """Bring the tables up to this version; a filled database is saved first."""

        from alembic.script import ScriptDirectory
        from alembic.util import CommandError

        scripts = ScriptDirectory(str(self._program.migrations))
        applied, newest = self._applied_revision(), scripts.get_current_head()
        if applied == newest:
            return
        if applied is not None:
            try:
                scripts.get_revision(applied)
            except CommandError as exc:
                raise LauncherError(
                    "Your data was last used by a newer version of the app. "
                    "Please install that version, or a later one."
                ) from exc
            self._back_up(applied)
        status = run_tool(
            "migrations",
            [
                str(self._program.python),
                *PYTHON_FLAGS,
                "-m",
                "alembic",
                "-c",
                str(self._program.alembic_ini),
                "upgrade",
                "head",
            ],
            log_file=self._setup_log,
            seconds=_MIGRATE_SECONDS,
            environment=environment,
            folder=self._program.app,
        )
        if status != 0:
            raise LauncherError(
                "The database could not be updated for this version. Nothing was lost"
                + (f": a copy is in {self._data.backups}." if applied else ".")
            )

    def _back_up(self, revision: str) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self._data.backups / f"agici-{revision}-{stamp}.dump"
        partial = target.with_suffix(".partial")
        status = run_tool(
            "backup",
            [
                self._tool("pg_dump"),
                "-h",
                HOST,
                "-p",
                str(self.port),
                "-U",
                DATABASE_USER,
                "-w",
                "-Fc",
                *(f"--exclude-table-data={table}" for table in _LIVE_PRICE_TABLES),
                "-f",
                str(Path(self._paths.of(self._data.backups)) / partial.name),
                DATABASE_NAME,
            ],
            log_file=self._setup_log,
            seconds=_MIGRATE_SECONDS,
            environment={**self._environment, "PGPASSWORD": self._password()},
        )
        if status != 0:
            partial.unlink(missing_ok=True)
            raise LauncherError(
                "Your data could not be saved before the update, so nothing was changed. "
                "Is the disk full?"
            )
        _move(partial, target)
        logger.info("saved a copy of the database: %s", target.name)
        prune_backups(self._data.backups)


def prune_backups(folder: Path) -> None:
    """Keep the newest copies. Only files this program named itself are ever removed."""

    ours = [path for path in folder.iterdir() if _BACKUP_NAME.fullmatch(path.name)]
    ours.sort(key=lambda path: (path.name[-20:], path.name), reverse=True)
    for old in ours[BACKUPS_KEPT:]:
        old.unlink(missing_ok=True)


def _same_file(first: Path, second: Path) -> bool:
    try:
        return first.samefile(second)
    except OSError:
        return False


def _move(source: Path, target: Path) -> None:
    """A virus scanner may still be reading the new files: try for a few seconds."""

    for attempt in range(50):
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.2)
