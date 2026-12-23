"""What the launcher decides once and remembers: secrets, ports, and each program's environment.

Paths, ports and modes go to the programs through their environment, never through the user's
settings file, so moving the data folder or editing that file cannot change them. The settings
file holds the user's provider keys and is read by the API and the workers.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import socket
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from agici_desktop.errors import LauncherError
from agici_desktop.layout import Data, Program
from trading_platform.core.config import MIGRATIONS_DIR_VARIABLE, SETTINGS_FILE_VARIABLE, Settings
from trading_platform.core.private_file import make_private_directory, write_private_text

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
DATABASE_NAME = "agici"
DATABASE_USER = "agici"
# Preferred, not required. The address stays the same from start to start when it can, because the
# browser keeps the page's own settings (theme, layout) per address.
_API_PORT = 47615
_DATABASE_PORT = 47616

_RESET_VALID_SECONDS = 15 * 60

_SETTINGS_HEADER = "# Your keys for A.G.I.C.I. Written by the app; keep this file private.\n"
# Inherited variables that would change what the programs do: PostgreSQL's and Python's own, ours,
# and anything that looks like a credential (they get only the keys saved in the app).
_NOT_INHERITED = re.compile(
    r"(PG|PYTHON|AGICI_|SEC_USER_AGENT_|MKK_|VIRTUAL_ENV$|UV_).*|.*_(KEY|KEY_ID|TOKEN|SECRET|PASSWORD)"
)


@dataclass(frozen=True)
class Ports:
    api: int
    database: int


def prepare_data_folder(data: Data) -> None:
    """Create what is missing; never replace anything that exists."""

    try:
        make_private_directory(data.root)
        make_private_directory(data.secrets)
        for folder in (data.app_data, data.logs, data.backups, data.window):
            folder.mkdir(exist_ok=True)
        if not data.settings_file.is_file():
            write_private_text(data.settings_file, _SETTINGS_HEADER)
        if not data.session_pepper.is_file():
            write_private_text(data.session_pepper, secrets.token_urlsafe(32))
        if not data.database_password.is_file():
            if data.cluster.exists():
                raise LauncherError(
                    f"The database password file is missing: {data.database_password}\n"
                    "Without it your data cannot be opened. Put the file back from a copy."
                )
            write_private_text(data.database_password, secrets.token_urlsafe(32))
    except OSError as exc:
        raise LauncherError(f"The data folder cannot be used: {data.root}\n{exc.strerror}") from exc


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def _any_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((HOST, 0))
        port: int = probe.getsockname()[1]
        return port


def choose_ports(data: Data) -> Ports:
    remembered = read_ports(data.ports_file)
    api = remembered.api if port_is_free(remembered.api) else _any_free_port()
    database = remembered.database
    while database == api or not port_is_free(database):
        database = _any_free_port()
    ports = Ports(api=api, database=database)
    if ports != remembered:
        logger.info("a usual port is busy: using %s and %s", api, database)
    remember_ports(data, ports)
    return ports


def remember_ports(data: Data, ports: Ports) -> None:
    text = json.dumps({"api_port": ports.api, "database_port": ports.database}) + "\n"
    write_private_text(data.ports_file, text)


def read_ports(path: Path) -> Ports:
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        ports = Ports(api=int(stored["api_port"]), database=int(stored["database_port"]))
        if all(1024 <= port <= 65535 for port in (ports.api, ports.database)):
            return ports
    except (OSError, ValueError, KeyError, TypeError):
        pass  # missing on the first run, or damaged: the usual ports are always a good answer
    return Ports(api=_API_PORT, database=_DATABASE_PORT)


def clean_environment(inherited: Mapping[str, str]) -> dict[str, str]:
    ours = {name.upper() for name in Settings.model_fields}
    return {
        name: value
        for name, value in inherited.items()
        if name.upper() not in ours and _NOT_INHERITED.fullmatch(name.upper()) is None
    }


def program_environment(
    inherited: Mapping[str, str], program: Program, data: Data, ports: Ports
) -> dict[str, str]:
    """For the API, the workers and the migrations."""

    return {
        **clean_environment(inherited),
        "APP_ENV": "production",
        "APP_NAME": "A.G.I.C.I.",
        "APP_HOST": HOST,
        "APP_PORT": str(ports.api),
        "APP_FRONTEND_ORIGIN": f"http://{HOST}:{ports.api}",
        "DESKTOP_MODE": "true",
        "DESKTOP_WEB_ROOT": str(program.web),
        "DESKTOP_RESET_FILE": str(data.reset_request),
        "POSTGRES_HOST": HOST,
        "POSTGRES_PORT": str(ports.database),
        "POSTGRES_DB": DATABASE_NAME,
        "POSTGRES_USER": DATABASE_USER,
        "POSTGRES_PASSWORD_FILE": str(data.database_password),
        # plain HTTP on this computer: a browser would refuse the Secure "__Host-" cookie
        "SESSION_COOKIE_NAME": "agici_session",
        "SESSION_COOKIE_SECURE": "false",
        "SESSION_PEPPER_FILE": str(data.session_pepper),
        "DATA_ROOT": str(data.app_data),
        "DATA_SOURCE_CONFIG": str(program.source_config),
        "SEC_USER_AGENT_APP_NAME": "AGICI",
        # said here as well as in Settings: no saved setting can turn it on (ADR-0103)
        "MARKET_DATA_COINBASE_ENABLED": "false",
        SETTINGS_FILE_VARIABLE: str(data.settings_file),
        MIGRATIONS_DIR_VARIABLE: str(program.migrations),
    }


def owner_token() -> tuple[str, str]:
    """A fresh one-time token and its SHA-256. The API gets only the second."""

    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def allow_password_reset(data: Data) -> str:
    """The user, at this computer, asked for a new password: a fresh token. The API finds its hash
    and its end time in a private file, so this also works while the app is already running."""

    token, digest = owner_token()
    request = {"token_sha256": digest, "expires_at": int(time.time()) + _RESET_VALID_SECONDS}
    write_private_text(data.reset_request, json.dumps(request))
    return token


def forbid_password_reset(data: Data) -> None:
    data.reset_request.unlink(missing_ok=True)
