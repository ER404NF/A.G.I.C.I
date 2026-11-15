"""Headline search text is a literal substring, never a pattern (M9.26)."""

from __future__ import annotations

import pytest

from trading_platform.news.search import ESCAPE, contains_pattern


@pytest.mark.parametrize(
    ("typed", "pattern"),
    [
        ("rates", "%rates%"),
        ("100%", "%100\\%%"),
        ("rates_up", "%rates\\_up%"),
        ("a\\b", "%a\\\\b%"),
        ("%_\\", "%\\%\\_\\\\%"),
        ("", "%%"),
    ],
)
def test_wildcards_and_the_escape_character_mean_themselves(typed: str, pattern: str) -> None:
    assert ESCAPE == "\\"
    assert contains_pattern(typed) == pattern
