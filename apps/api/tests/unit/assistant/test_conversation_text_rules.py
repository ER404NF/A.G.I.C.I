"""The small text rules of stored conversations (M10.43, M10.45, M10.46), without a database."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from trading_platform.assistant.persistence.models import DEFAULT_TITLE
from trading_platform.assistant.persistence.store import (
    DERIVED_TITLE_CHARS,
    HISTORY_MESSAGES,
    LIST_LIMIT,
    MAX_TITLE_CHARS,
    ConversationStore,
    InvalidConversation,
    _required_utc,
    _utc,
    clean_title,
    derive_title,
    history_text,
)

ELLIPSIS = "…"


class TestCleanTitle:
    def test_the_limits_are_the_documented_ones(self) -> None:
        assert (MAX_TITLE_CHARS, DERIVED_TITLE_CHARS, LIST_LIMIT, HISTORY_MESSAGES) == (
            120,
            60,
            50,
            12,
        )

    def test_it_is_trimmed_and_kept_on_one_line(self) -> None:
        assert clean_title("  My \n  research\tnotes  ") == "My research notes"

    def test_a_title_of_exactly_the_limit_is_accepted_and_one_more_is_not(self) -> None:
        assert clean_title("x" * 120) == "x" * 120
        with pytest.raises(InvalidConversation, match="at most 120"):
            clean_title("x" * 121)

    @pytest.mark.parametrize("blank", ["", " ", "\n\t "])
    def test_a_blank_title_is_refused(self, blank: str) -> None:
        with pytest.raises(InvalidConversation, match="needs text"):
            clean_title(blank)

    def test_the_length_is_counted_after_the_clean_up(self) -> None:
        assert clean_title("  " + "x" * 120 + " \n ") == "x" * 120


class TestDeriveTitle:
    def test_a_short_question_is_the_title_as_one_line(self) -> None:
        assert derive_title("  Explain\n the   chart ") == "Explain the chart"

    def test_a_question_of_exactly_sixty_characters_is_kept_whole(self) -> None:
        assert derive_title("z" * 60) == "z" * 60

    def test_a_longer_one_is_cut_to_sixty_with_an_ellipsis(self) -> None:
        title = derive_title("y" * 100)
        assert title == "y" * 59 + ELLIPSIS and len(title) == 60
        assert derive_title("y" * 61) == "y" * 59 + ELLIPSIS

    def test_the_cut_does_not_end_on_a_space(self) -> None:
        title = derive_title("word " * 30)
        assert not title[:-1].endswith(" ") and title.endswith(ELLIPSIS)

    @pytest.mark.parametrize("blank", ["", "   ", "\n"])
    def test_nothing_to_go_on_keeps_the_default_title(self, blank: str) -> None:
        assert derive_title(blank) == DEFAULT_TITLE


class TestHistoryText:
    def test_an_earlier_answers_source_markers_are_removed(self) -> None:
        assert history_text("assistant", "Revenue was 95 [E1] and fell [E12].") == (
            "Revenue was 95 and fell."
        )

    def test_a_marker_in_the_middle_closes_up(self) -> None:
        assert history_text("assistant", "A [E3] B") == "A B"

    def test_the_general_marker_stays_because_it_means_the_same_in_any_run(self) -> None:
        assert history_text("assistant", "RSI ranges 0 to 100 [general].") == (
            "RSI ranges 0 to 100 [general]."
        )

    def test_what_the_user_wrote_is_never_edited(self) -> None:
        assert history_text("user", "  What does [E1] mean in my notes? ") == (
            "What does [E1] mean in my notes?"
        )

    def test_an_answer_that_was_only_markers_becomes_empty(self) -> None:
        assert history_text("assistant", "[E1] [E2]") == ""


class TestTimes:
    def test_a_time_leaves_in_utc_whatever_zone_it_was_read_in(self) -> None:
        bangkok = datetime(2026, 10, 20, 16, 5, tzinfo=timezone(timedelta(hours=7)))
        assert _required_utc(bangkok) == datetime(2026, 10, 20, 9, 5, tzinfo=UTC)
        assert _required_utc(bangkok).utcoffset() == timedelta(0)
        assert _utc(bangkok) == _required_utc(bangkok)

    def test_no_time_is_no_time(self) -> None:
        assert _utc(None) is None


class TestWhatCreateRefusesBeforeTouchingTheDatabase:
    """These are refused by the store itself, so no session is needed to see it."""

    NOW = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)

    async def create(self, **kwargs: Any) -> None:
        store = ConversationStore(None)  # type: ignore[arg-type]
        await store.create(uuid.uuid4(), now=self.NOW, **kwargs)

    async def test_an_unknown_scope_is_named_as_such(self) -> None:
        with pytest.raises(InvalidConversation, match="not a conversation scope"):
            await self.create(scope="EVERYTHING")

    async def test_a_time_without_a_zone_is_refused(self) -> None:
        with pytest.raises(InvalidConversation, match="time zone"):
            await self.create(scope="REPLAY_BOUND", as_of=datetime(2026, 1, 1))

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"scope": "GLOBAL", "instrument_id": uuid.uuid4()},
            {"scope": "GLOBAL", "as_of": datetime(2026, 1, 1, tzinfo=UTC)},
            {"scope": "INSTRUMENT_BOUND"},
            {
                "scope": "INSTRUMENT_BOUND",
                "instrument_id": uuid.uuid4(),
                "as_of": datetime(2026, 1, 1, tzinfo=UTC),
            },
            {"scope": "REPLAY_BOUND"},
        ],
    )
    async def test_a_scope_that_does_not_fit_its_binding_is_refused(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(InvalidConversation, match="does not fit that binding"):
            await self.create(**kwargs)

    async def test_a_bad_title_is_refused(self) -> None:
        with pytest.raises(InvalidConversation, match="needs text"):
            await self.create(title="   ")
