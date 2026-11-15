"""Shared parser plumbing (M3.7.3, M3.13).

Parsers are **pure**: bytes in, typed records + warnings out. They never touch
the database or the network, and never write canonical identity tables — that
is reconciliation's job (M3.5.9: "Never let a parser write canonical identity
tables directly"). Untrusted input is the rule: a 200 response can be an HTML
challenge page, a truncated file or a renamed schema, and each of those must be
*detected*, not parsed into a mass delisting (M3.7.3).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field


class SchemaMismatchError(ValueError):
    """The expected header/schema is not present (an anomaly-gate trigger)."""


class NotADataFileError(ValueError):
    """The body is not the expected data type (HTML challenge page, binary, empty)."""


@dataclass(frozen=True)
class ParseWarning:
    code: str
    message: str
    line: int | None = None


@dataclass
class ParseResult[T]:
    """What a parser produced, including everything it refused.

    ``total_rows`` counts data rows seen; ``unparsable`` those that could not
    become a record. Their ratio feeds the >5% unparsable anomaly gate."""

    records: list[T] = field(default_factory=list)
    warnings: list[ParseWarning] = field(default_factory=list)
    total_rows: int = 0
    unparsable: int = 0
    footer: dict[str, str | None] = field(default_factory=dict)

    @property
    def unparsable_ratio(self) -> float:
        return self.unparsable / self.total_rows if self.total_rows else 0.0


_HTML_MARKERS = (b"<!doctype html", b"<html", b"<head", b"<body", b"<script")


def decode_text(data: bytes) -> str:
    """UTF-8 (BOM tolerated) or a clear error. Rejects empty bodies, NUL bytes
    (binary) and HTML — the "HTTP 200 body is an error/HTML challenge" case."""

    if not data or not data.strip():
        raise NotADataFileError("empty body")
    if b"\x00" in data[:4096]:
        raise NotADataFileError("binary content (NUL bytes)")
    head = data[:2048].lstrip().lower()
    if any(head.startswith(marker) or marker in head[:512] for marker in _HTML_MARKERS):
        raise NotADataFileError("body looks like an HTML page, not the expected data file")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise NotADataFileError(f"not valid UTF-8: {exc.reason}") from exc


@dataclass(frozen=True)
class PipeTable:
    rows: list[tuple[int, list[str]]]  # (1-based line number, cells)
    footer: str | None


def read_pipe_table(
    text: str,
    *,
    accepted_headers: Sequence[Sequence[str]],
    footer_prefix: str = "File Creation Time:",
) -> PipeTable:
    """Split a pipe-delimited file into header-validated rows and its footer.

    The header must match one of ``accepted_headers`` EXACTLY (M3.7.3 "expected
    header/schema disappears"); a missing/renamed column raises rather than being
    guessed at. Trailing/blank lines are ignored; the footer line is returned
    separately and never treated as a security (M3.13)."""

    lines = text.splitlines()
    if not lines:
        raise NotADataFileError("no lines")
    header = [cell.strip() for cell in lines[0].rstrip("\r\n").split("|")]
    matched = next((list(a) for a in accepted_headers if header == list(a)), None)
    if matched is None:
        raise SchemaMismatchError(
            f"unexpected header: {header!r}; expected one of "
            f"{[list(a) for a in accepted_headers]!r}"
        )

    rows: list[tuple[int, list[str]]] = []
    footer: str | None = None
    for number, line in enumerate(lines[1:], start=2):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(footer_prefix):
            footer = stripped
            continue
        rows.append((number, [cell.strip() for cell in stripped.split("|")]))
    return PipeTable(rows=rows, footer=footer)


def parse_yn(value: str) -> bool | None:
    """``Y``/``N`` -> bool; blank -> None; anything else raises ValueError."""

    if value == "Y":
        return True
    if value == "N":
        return False
    if value == "":
        return None
    raise ValueError(f"expected Y/N, got {value!r}")


def parse_optional_int(value: str) -> int | None:
    if value == "":
        return None
    number = int(value)
    if number < 0:
        raise ValueError(f"negative value {value!r}")
    return number
