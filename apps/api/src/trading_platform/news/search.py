"""Headline search shared by the API and the command line."""

from __future__ import annotations

ESCAPE = "\\"


def contains_pattern(text: str) -> str:
    """A literal substring match for ``ILIKE`` with ``escape=ESCAPE``: ``%``, ``_`` and the escape
    character in the search text mean themselves, not wildcards."""

    escaped = text.replace(ESCAPE, ESCAPE * 2).replace("%", ESCAPE + "%").replace("_", ESCAPE + "_")
    return f"%{escaped}%"
