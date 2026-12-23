"""Provider keys entered in the installed app (ADR-0103).

Keys are write-only: they go from the owner's form to the settings file in the owner's own data
folder, and nothing here returns, logs or repeats one. The file is the dotenv file the rest of the
backend already reads (``core/config.py``), so a saved key is used after a restart.

A value may contain only characters that mean nothing to any reader of that file: no line break
(which could add another setting), no quote, ``#``, ``$`` (dotenv expands ``${NAME}``), backslash
or space.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from trading_platform.core.config import OFF_IN_DESKTOP_APP
from trading_platform.core.private_file import write_private_text

MAX_VALUE_CHARS = 512
_KEY_VALUE = re.compile(r"[A-Za-z0-9._~+/=:@-]+")
_EMAIL_VALUE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_HEADER = "# Your keys for A.G.I.C.I. Written by the app; keep this file private.\n"
_write_lock = threading.Lock()


@dataclass(frozen=True)
class KeyField:
    name: str
    label: str
    secret: bool = True


@dataclass(frozen=True)
class KeySet:
    id: str
    fields: tuple[KeyField, ...]


KEY_SETS: Mapping[str, KeySet] = {
    key_set.id: key_set
    for key_set in (
        KeySet(
            "us_market",
            (
                KeyField("ALPACA_API_KEY_ID", "API key ID"),
                KeyField("ALPACA_API_SECRET_KEY", "API secret key"),
            ),
        ),
        KeySet("forex", (KeyField("TIINGO_API_KEY", "API token"),)),
        KeySet(
            "sec_filings",
            (KeyField("SEC_USER_AGENT_CONTACT_EMAIL", "Contact email", secret=False),),
        ),
        KeySet("ai_nvidia", (KeyField("NVIDIA_API_KEY", "API key"),)),
    )
}


def offered() -> dict[str, KeySet]:
    """What the installed app has a form for."""

    return {
        key_set.id: key_set
        for key_set in KEY_SETS.values()
        if not any(field.name in OFF_IN_DESKTOP_APP for field in key_set.fields)
    }


class InvalidKeyValue(ValueError):
    """The message names the field only, never what was typed."""


def validate(key_set: KeySet, values: Mapping[str, str]) -> dict[str, str]:
    known = {field.name: field for field in key_set.fields}
    if not values or not set(values) <= set(known):
        raise InvalidKeyValue("Send only the fields this connection has.")
    clean: dict[str, str] = {}
    for name, raw in values.items():
        field = known[name]
        value = raw.strip(" ")
        pattern = _KEY_VALUE if field.secret else _EMAIL_VALUE
        if not value or len(value) > MAX_VALUE_CHARS or pattern.fullmatch(value) is None:
            kind = "a key" if field.secret else "an email address"
            raise InvalidKeyValue(f"{field.label} does not look like {kind}. Copy it again.")
        clean[name] = value
    return clean


def save(path: Path, values: Mapping[str, str]) -> None:
    _rewrite(path, set(values), [f"{name}={value}" for name, value in values.items()])


def remove(path: Path, key_set: KeySet) -> None:
    _rewrite(path, {field.name for field in key_set.fields}, [])


def _rewrite(path: Path, names: set[str], added: list[str]) -> None:
    """Drop every line that sets one of ``names``, keep the rest untouched, append ``added``."""

    with _write_lock:
        text = path.read_text(encoding="utf-8") if path.is_file() else _HEADER
        kept = [line for line in text.splitlines() if _name_of(line) not in names]
        write_private_text(path, "\n".join([*kept, *added]) + "\n")


def _name_of(line: str) -> str | None:
    stripped = line.strip()
    if stripped.startswith("#") or "=" not in stripped:
        return None
    return stripped.partition("=")[0].strip().removeprefix("export ").strip()
