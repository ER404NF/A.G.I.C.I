"""M10.61: bounds on the tool loop. A model that keeps asking is stopped (AI_TOOL_LOOP), the same
call is not repeated more than twice, and a refused round costs nothing."""

from __future__ import annotations

import pytest

from trading_platform.assistant.providers.base import ToolCall
from trading_platform.assistant.tools.loop_guard import (
    CODE,
    MAX_CALLS,
    MAX_IDENTICAL,
    MAX_ROUNDS,
    LoopGuard,
    ToolLoopExceeded,
    call_key,
)


def tc(name: str = "t", arguments: str = "{}", call_id: str = "c") -> ToolCall:
    return ToolCall(call_id, name, arguments)


def distinct(n: int, start: int = 0) -> tuple[ToolCall, ...]:
    return tuple(tc(arguments=f'{{"n": {i}}}', call_id=f"c{i}") for i in range(start, start + n))


class TestBounds:
    def test_the_spec_defaults(self) -> None:
        assert (MAX_ROUNDS, MAX_CALLS, MAX_IDENTICAL, CODE) == (8, 20, 2, "AI_TOOL_LOOP")
        guard = LoopGuard()
        assert (guard.max_rounds, guard.max_calls, guard.max_identical) == (8, 20, 2)

    def test_eight_rounds_are_allowed_and_the_ninth_is_not(self) -> None:
        guard = LoopGuard()
        for round_number in range(MAX_ROUNDS):
            guard.start_round(distinct(1, start=round_number))
        assert guard.rounds == 8
        with pytest.raises(ToolLoopExceeded, match="rounds") as exc:
            guard.start_round(distinct(1, start=100))
        assert exc.value.code == "AI_TOOL_LOOP"

    def test_twenty_calls_are_allowed_and_the_twenty_first_is_not(self) -> None:
        guard = LoopGuard()
        guard.start_round(distinct(10))
        guard.start_round(distinct(10, start=10))
        assert guard.calls == 20
        with pytest.raises(ToolLoopExceeded, match="tool calls"):
            guard.start_round(distinct(1, start=50))

    def test_one_round_with_too_many_calls_is_refused_whole(self) -> None:
        guard = LoopGuard()
        with pytest.raises(ToolLoopExceeded, match="tool calls"):
            guard.start_round(distinct(21))
        assert (guard.rounds, guard.calls) == (0, 0)

    def test_twenty_calls_in_one_round_are_allowed(self) -> None:
        guard = LoopGuard()
        guard.start_round(distinct(20))
        assert (guard.rounds, guard.calls) == (1, 20)

    def test_the_same_call_twice_is_allowed_and_the_third_is_not(self) -> None:
        guard = LoopGuard()
        guard.start_round((tc(),))
        guard.start_round((tc(),))
        with pytest.raises(ToolLoopExceeded, match="same call"):
            guard.start_round((tc(),))

    def test_the_same_call_three_times_in_one_round_is_refused(self) -> None:
        with pytest.raises(ToolLoopExceeded, match="same call"):
            LoopGuard().start_round((tc(call_id="a"), tc(call_id="b"), tc(call_id="c")))

    def test_two_in_one_round_then_one_more_is_refused(self) -> None:
        guard = LoopGuard()
        guard.start_round((tc(call_id="a"), tc(call_id="b")))
        with pytest.raises(ToolLoopExceeded, match="same call"):
            guard.start_round((tc(call_id="c"),))

    def test_a_refused_round_costs_nothing(self) -> None:
        guard = LoopGuard()
        guard.start_round((tc(),))
        guard.start_round((tc(),))
        before = (guard.rounds, guard.calls)
        with pytest.raises(ToolLoopExceeded):
            guard.start_round((tc("other"), tc()))  # the second call is the third identical one
        assert (guard.rounds, guard.calls) == before
        guard.start_round((tc("other"),))  # "other" was not counted by the refused round
        guard.start_round((tc("other"),))
        with pytest.raises(ToolLoopExceeded, match="same call"):
            guard.start_round((tc("other"),))

    def test_custom_bounds(self) -> None:
        guard = LoopGuard(max_rounds=1, max_calls=2, max_identical=1)
        guard.start_round(distinct(2))
        with pytest.raises(ToolLoopExceeded, match="rounds"):
            guard.start_round(distinct(1, start=9))
        with pytest.raises(ToolLoopExceeded, match="same call"):
            LoopGuard(max_identical=1).start_round((tc(call_id="a"), tc(call_id="b")))

    def test_an_empty_round_still_counts_as_a_round(self) -> None:
        guard = LoopGuard(max_rounds=2)
        guard.start_round(())
        guard.start_round(())
        with pytest.raises(ToolLoopExceeded, match="rounds"):
            guard.start_round(())

    def test_the_error_names_the_code_and_the_bound(self) -> None:
        with pytest.raises(ToolLoopExceeded) as exc:
            LoopGuard(max_calls=1).start_round(distinct(2))
        assert str(exc.value).startswith("AI_TOOL_LOOP: ") and "1 tool calls" in exc.value.reason


class TestIdentity:
    def test_spacing_and_key_order_do_not_make_a_call_new(self) -> None:
        a = tc(arguments='{"a": 1, "b": 2}')
        b = tc(arguments='{"b":2,"a":1}')
        c = tc(arguments='  {"a" : 1 ,\n "b" : 2}  ')
        assert call_key(a) == call_key(b) == call_key(c)

    def test_a_different_tool_or_different_arguments_is_a_different_call(self) -> None:
        keys = {
            call_key(tc("a", '{"x": 1}')),
            call_key(tc("b", '{"x": 1}')),
            call_key(tc("a", '{"x": 2}')),
            call_key(tc("a", '{"x": "1"}')),
            call_key(tc("a", "{}")),
        }
        assert len(keys) == 5

    def test_the_call_id_does_not_matter(self) -> None:
        assert call_key(tc(call_id="one")) == call_key(tc(call_id="two"))

    def test_the_tool_name_and_arguments_cannot_blur_together(self) -> None:
        assert call_key(tc("ab", "{}")) != call_key(tc("a", "b{}"))

    def test_unparseable_arguments_are_keyed_by_their_text(self) -> None:
        assert call_key(tc(arguments="{oops")) == call_key(tc(arguments="{oops"))
        assert call_key(tc(arguments="{oops")) != call_key(tc(arguments="{oops2"))

    def test_the_same_call_in_different_spacing_counts_against_the_same_limit(self) -> None:
        guard = LoopGuard()
        guard.start_round((tc(arguments='{"a": 1}'),))
        guard.start_round((tc(arguments='{"a":1}'),))
        with pytest.raises(ToolLoopExceeded, match="same call"):
            guard.start_round((tc(arguments='{ "a" : 1 }'),))
