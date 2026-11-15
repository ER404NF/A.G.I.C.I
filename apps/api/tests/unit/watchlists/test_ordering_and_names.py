"""Spaced-integer ordering (M3.12.3) and name policy (M3.12.1) — pure."""

from __future__ import annotations

import pytest

from trading_platform.watchlists import ordering
from trading_platform.watchlists.service import (
    InvalidWatchlistNameError,
    clean_name,
    normalize_name,
)


def test_append_and_renumber_use_spaced_integers() -> None:
    assert ordering.append_position(None) == 1024
    assert ordering.append_position(2048) == 3072
    assert ordering.renumber(3) == [1024, 2048, 3072]
    assert ordering.renumber(0) == []


def test_between_takes_the_midpoint_and_never_uses_floats() -> None:
    assert ordering.between(1024, 2048) == 1536
    assert ordering.between(None, None) == 1024
    assert ordering.between(1024, None) == 2048
    assert ordering.between(None, 2048) == 1024
    assert isinstance(ordering.between(1024, 2048), int)


def test_exhausted_gap_returns_none_so_the_list_is_renumbered() -> None:
    assert ordering.between(5, 6) is None
    assert ordering.between(5, 5) is None
    assert ordering.between(None, 1) is None


def test_repeated_midpoint_insertion_eventually_needs_renumbering() -> None:
    before, after = 1024, 2048
    inserted = 0
    while (position := ordering.between(before, after)) is not None:
        after = position
        inserted += 1
        assert before < position
    assert inserted == 10  # 1024 -> 1 gap after ten halvings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  US Market  ", "US Market"),
        ("Turkish Market", "Turkish Market"),
        ("Keep an eye on it", "Keep an eye on it"),
        ("Very Important \U0001f680", "Very Important \U0001f680"),
        ("Şişecam Listesi", "Şişecam Listesi"),
        ("a" * 100, "a" * 100),
        ("\U0001f468‍\U0001f4bb dev stocks", "\U0001f468‍\U0001f4bb dev stocks"),
    ],
)
def test_valid_names_are_trimmed_and_preserved(raw: str, expected: str) -> None:
    assert clean_name(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "   ", "a" * 101, "bad\x00name", "tab\tname", "new\nline", "bell\x07", "x‮y"]
)
def test_invalid_names_are_rejected(raw: str) -> None:
    with pytest.raises(InvalidWatchlistNameError):
        clean_name(raw)


def test_no_reserved_names() -> None:
    for name in ("Favorites", "All", "default", "Forex", "Watchlist"):
        assert clean_name(name) == name


def test_normalization_makes_case_and_spacing_variants_collide() -> None:
    assert normalize_name("US  Market") == normalize_name("us market")
    assert normalize_name("ＵＳ Market") == normalize_name("US Market")  # NFKC
    assert normalize_name("Forex") != normalize_name("Forex 2")
