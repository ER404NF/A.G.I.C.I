"""Section names that grow when compared without case still fit their column."""

from __future__ import annotations

from trading_platform.watchlists.sections import NAME_MAX, clean_section_name


def test_a_name_that_grows_when_folded_still_fits() -> None:
    name, normalized = clean_section_name("\u00df" * NAME_MAX)
    assert len(name) == NAME_MAX and len(normalized) <= NAME_MAX
