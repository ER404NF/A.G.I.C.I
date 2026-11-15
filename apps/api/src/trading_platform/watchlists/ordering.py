"""Spaced-integer ordering (M3.12.3). No floating point, ever.

Positions start at 1024 and step by 1024. Inserting between two neighbours takes the
midpoint; when the gap is exhausted the caller renumbers the whole list in the same
transaction (``renumber``).
"""

from __future__ import annotations

from collections.abc import Sequence

STEP = 1024


def append_position(last: int | None) -> int:
    return STEP if last is None else last + STEP


def between(before: int | None, after: int | None) -> int | None:
    """Position strictly between ``before`` and ``after`` (either may be None for the
    list edge), or None when no integer fits and the list must be renumbered."""

    if before is None and after is None:
        return STEP
    if after is None:
        return None if before is None else before + STEP
    if before is None:
        candidate = after // 2
        return candidate if 0 < candidate < after else None
    if after - before < 2:
        return None
    return before + (after - before) // 2


def renumber(count: int) -> list[int]:
    return [STEP * (index + 1) for index in range(count)]


def is_strictly_increasing(values: Sequence[int]) -> bool:
    return all(a < b for a, b in zip(values, values[1:], strict=False))
