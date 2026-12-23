"""Short display text for old news (the "storage" setting).

Nothing is deleted or rewritten: the stored summary, its revisions and hashes stay exactly as they
were (they are point-in-time evidence). Only what the News table SHOWS is shortened, and changing
the setting brings the full text straight back.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

DEFAULT_SHRINK_DAYS = 2
SHRINK_CHOICES = (1, 2, 7, 30, 90, 365)
MIN_DAYS, MAX_DAYS = 1, 365
TWO_LINES = 200  # about two lines of the table

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def compact_text(text: str, limit: int = TWO_LINES) -> str:
    """At most two sentences and ``limit`` characters, cut at a word with an ellipsis."""

    flat = " ".join(text.split())
    if not flat:
        return ""
    short = " ".join(_SENTENCE_END.split(flat)[:2])
    if len(short) <= limit:
        return short
    cut = short[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut or short[: limit - 1]}…"


def is_old(seen: datetime, now: datetime, days: int | None) -> bool:
    """``days`` None means never shrink."""

    return days is not None and now - seen > timedelta(days=days)


def display_summary(
    summary: str | None, seen: datetime, now: datetime, days: int | None
) -> tuple[str | None, bool]:
    """The text to show and whether it was shortened."""

    if summary is None or not is_old(seen, now, days):
        return summary, False
    short = compact_text(summary)
    return short, short != " ".join(summary.split())
