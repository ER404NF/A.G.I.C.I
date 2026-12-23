"""The two-line summary rules: only the display changes, never the stored text."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from trading_platform.news.compact import compact_text, display_summary, is_old

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def test_two_sentences_at_most() -> None:
    text = "First one. Second one! Third one? Fourth."
    assert compact_text(text) == "First one. Second one!"


def test_a_long_sentence_is_cut_at_a_word_with_an_ellipsis() -> None:
    text = "word " * 100
    out = compact_text(text, limit=50)
    assert out.endswith("…") and len(out) <= 50 and " …" not in out


def test_whitespace_is_flattened_and_empty_stays_empty() -> None:
    assert compact_text("a\n\n  b\tc") == "a b c"
    assert compact_text("  \n ") == ""


def test_age_and_never() -> None:
    assert is_old(NOW - timedelta(days=3), NOW, 2) is True
    assert is_old(NOW - timedelta(days=2), NOW, 2) is False  # exactly two days is not older
    assert is_old(NOW - timedelta(days=999), NOW, None) is False


def test_display_summary_only_shortens_old_long_text() -> None:
    long = "One. Two. Three."
    old = NOW - timedelta(days=5)
    assert display_summary(long, old, NOW, 2) == ("One. Two.", True)
    assert display_summary(long, NOW, NOW, 2) == (long, False)  # new: untouched
    assert display_summary("Short.", old, NOW, 2) == ("Short.", False)  # nothing to cut
    assert display_summary(None, old, NOW, 2) == (None, False)
    assert display_summary(long, old, NOW, None) == (long, False)  # never shrink
