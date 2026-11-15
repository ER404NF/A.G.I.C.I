"""Small things every tool needs: the decision time, UTC text and fenced outside strings.

* The **decision time** is the turn's point in time when there is one and the application clock
  otherwise. It comes from the server's ``ToolContext``; no tool takes a time of knowledge from the
  model (M10.27).
* Times are written as UTC with a ``Z`` whatever zone the database session reported.
* Text that came from outside this system (a vendor's instrument name, a headline, a calendar note)
  is cleaned and kept under an ``untrusted`` key with what was done to it, and instruction-like text
  is flagged, never obeyed (M10.29, ADR-0043). A value that is meant to be an identifier (a ticker,
  a code) is shown plainly only if it has the shape of one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from trading_platform.assistant.tools.registry import ToolContext
from trading_platform.news.evidence import clean


def utc(moment: datetime) -> str:
    """A moment as UTC text with a ``Z``, whatever zone the database session reported it in."""

    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def decision_time(context: ToolContext) -> datetime:
    """The moment a result is as of: the turn's point in time, else now (set by the server)."""

    return context.as_of if context.as_of is not None else context.now


def json_size(body: Mapping[str, Any]) -> int:
    """The bytes ``body`` takes as a tool result: the executor serializes it exactly this way, so a
    tool that keeps its result within a budget by this measure is within the executor's cap."""

    return len(json.dumps(body, ensure_ascii=True, sort_keys=True, separators=(",", ":")))


def untrusted(text: str | None, limit: int) -> dict[str, Any] | None:
    cleaned = clean(text, limit)
    if cleaned is None:
        return None
    return {
        "text": cleaned.text,
        "truncated": cleaned.truncated,
        "characters_removed": cleaned.characters_removed,
        "instruction_like": list(cleaned.instruction_like),
    }


_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:/_-]{0,39}")


def plain_identifier(text: str | None) -> str | None:
    """``text`` if it has the shape of a ticker or code (so it can stand as an id), else None."""

    return text if text is not None and _IDENTIFIER.fullmatch(text) else None
