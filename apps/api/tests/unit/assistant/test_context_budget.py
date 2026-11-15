"""The context budget (M10.30-M10.32): the estimate and the order in which a request shrinks."""

from __future__ import annotations

import pytest

from trading_platform.assistant.context import (
    BUDGET_TOKENS,
    CHARS_PER_TOKEN,
    DEEP_ANALYSIS,
    DEFAULT_OUTPUT_TOKENS,
    FAST_ANALYSIS,
    FILING_COMPARE,
    MESSAGE_OVERHEAD_TOKENS,
    ContextTooLarge,
    declaration_tokens,
    estimate_tokens,
    fit,
    message_tokens,
    request_tokens,
    stub_for,
)
from trading_platform.assistant.providers.base import ChatMessage, ToolCall, ToolDeclaration

NO_TOOLS: tuple[ToolDeclaration, ...] = ()
SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def text(tokens: int) -> str:
    """A string that estimates to exactly ``tokens`` tokens."""

    return "x" * (tokens * CHARS_PER_TOKEN)


def weigh(tokens: int) -> int:
    return tokens + MESSAGE_OVERHEAD_TOKENS


def conversation(*, history: int, results: int, size: int = 100) -> list[ChatMessage]:
    """system, ``history`` earlier messages, the question, then ``results`` tool rounds."""

    messages = [ChatMessage("system", text(size))]
    for i in range(history):
        messages.append(ChatMessage("user" if i % 2 == 0 else "assistant", f"h{i}" + text(size)))
    messages.append(ChatMessage("user", "question " + text(size)))
    for i in range(results):
        call = ToolCall(f"call_{i}", "echo", "{}")
        messages.append(ChatMessage("assistant", None, (call,)))
        messages.append(ChatMessage("tool", f"result{i}" + text(size), tool_call_id=f"call_{i}"))
    return messages


# ---- the estimate -------------------------------------------------------------------------------


def test_the_classes_and_their_budgets() -> None:
    assert BUDGET_TOKENS == {FAST_ANALYSIS: 24_000, DEEP_ANALYSIS: 96_000, FILING_COMPARE: 128_000}
    assert (FAST_ANALYSIS, DEEP_ANALYSIS, FILING_COMPARE) == (
        "FAST_ANALYSIS",
        "DEEP_ANALYSIS",
        "FILING_COMPARE",
    )
    assert (CHARS_PER_TOKEN, MESSAGE_OVERHEAD_TOKENS, DEFAULT_OUTPUT_TOKENS) == (3, 4, 2_000)


@pytest.mark.parametrize(
    ("chars", "tokens"), [(0, 0), (1, 1), (2, 1), (3, 1), (4, 2), (6, 2), (7, 3), (3000, 1000)]
)
def test_the_estimate_rounds_up_at_three_characters_a_token(chars: int, tokens: int) -> None:
    assert estimate_tokens("x" * chars) == tokens


def test_a_message_weighs_its_text_its_overhead_and_its_tool_calls() -> None:
    assert message_tokens(ChatMessage("user", text(10))) == weigh(10)
    assert message_tokens(ChatMessage("assistant", "")) == MESSAGE_OVERHEAD_TOKENS
    call = ToolCall("c1", "get_visible_bars", '{"a": 1}')
    with_call = ChatMessage("assistant", text(5), (call,))
    expected = weigh(5) + estimate_tokens("get_visible_bars") + estimate_tokens('{"a": 1}')
    assert message_tokens(with_call) == expected


def test_a_tool_schema_weighs_its_name_description_and_parameters() -> None:
    declaration = ToolDeclaration("get_x", "Does x.", SCHEMA)
    assert declaration_tokens([declaration]) == (
        estimate_tokens("get_x")
        + estimate_tokens("Does x.")
        + estimate_tokens(str(declaration.parameters))
    )
    assert declaration_tokens([declaration, declaration]) == 2 * declaration_tokens([declaration])
    assert declaration_tokens([]) == 0


def test_a_request_weighs_messages_tools_and_the_room_kept_for_the_answer() -> None:
    declaration = ToolDeclaration("t", "d", SCHEMA)
    messages = [ChatMessage("system", text(7)), ChatMessage("user", text(3))]
    assert request_tokens(messages, [declaration], 500) == (
        weigh(7) + weigh(3) + declaration_tokens([declaration]) + 500
    )


def test_the_stub_for_a_left_out_result_says_so_and_names_its_tool() -> None:
    assert stub_for("get_news_events") == (
        '<external_evidence tool="get_news_events" omitted="true">'
        '{"omitted_for_budget":true}</external_evidence>'
    )


# ---- fitting ------------------------------------------------------------------------------------


def run(
    messages: list[ChatMessage], budget: int, history: int, reserved: int = 0, **kw: dict[str, str]
):  # type: ignore[no-untyped-def]
    names = kw.get("names", {})
    return fit(
        messages,
        NO_TOOLS,
        budget=budget,
        reserved_output=reserved,
        history=history,
        tool_names=names,
    )


def test_a_request_that_fits_is_returned_as_it_is() -> None:
    messages = conversation(history=2, results=1)
    total = request_tokens(messages, NO_TOOLS, 0)
    fitted = run(messages, total, history=2)
    assert list(fitted.messages) == messages and fitted.tokens == total
    assert (fitted.history_dropped, fitted.withdrawn_calls, fitted.trimmed) == (0, (), False)


def test_the_room_for_the_answer_counts_against_the_budget() -> None:
    messages = conversation(history=0, results=0)
    total = request_tokens(messages, NO_TOOLS, 0)
    assert run(messages, total, history=0, reserved=0).trimmed is False
    with pytest.raises(ContextTooLarge) as refused:
        run(messages, total, history=0, reserved=1)
    assert (refused.value.needed, refused.value.budget) == (total + 1, total)


def test_the_oldest_history_goes_first_and_only_as_much_as_needed() -> None:
    messages = conversation(history=4, results=0)
    each = message_tokens(messages[1])
    total = request_tokens(messages, NO_TOOLS, 0)
    fitted = run(messages, total - each - 1, history=4)  # two must go: one is not enough
    assert fitted.history_dropped == 2 and fitted.trimmed is True
    kept = [m.content for m in fitted.messages]
    assert kept[0] == messages[0].content and kept[1:] == [m.content for m in messages[3:]]
    exactly = run(messages, total - each, history=4)  # one is enough, to the token
    assert exactly.history_dropped == 1
    assert exactly.tokens == total - each


def test_the_system_message_and_the_question_are_never_dropped() -> None:
    messages = conversation(history=3, results=0)
    only = request_tokens([messages[0], messages[-1]], NO_TOOLS, 0)
    fitted = run(messages, only, history=3)
    assert [m.role for m in fitted.messages] == ["system", "user"]
    assert fitted.messages[-1].content == messages[-1].content
    assert fitted.history_dropped == 3


def test_when_history_is_gone_the_oldest_results_become_stubs_one_at_a_time() -> None:
    messages = conversation(history=0, results=3)
    total = request_tokens(messages, NO_TOOLS, 0)
    saved = message_tokens(messages[3]) - message_tokens(
        ChatMessage("tool", stub_for("echo"), tool_call_id="call_0")
    )
    fitted = run(messages, total - saved, history=0, names={"call_0": "echo"})
    assert fitted.withdrawn_calls == ("call_0",) and fitted.history_dropped == 0
    stubbed = fitted.messages[3]
    assert (stubbed.role, stubbed.tool_call_id, stubbed.content) == (
        "tool",
        "call_0",
        stub_for("echo"),
    )
    assert fitted.messages[5].content == messages[5].content  # the next result is untouched
    two = run(messages, total - saved - 1, history=0, names={"call_0": "echo", "call_1": "news"})
    assert two.withdrawn_calls == ("call_0", "call_1")
    assert two.messages[5].content == stub_for("news")
    assert two.messages[7].content == messages[7].content  # the newest result survives


def test_a_stub_keeps_the_message_and_the_call_that_asked_for_it() -> None:
    messages = conversation(history=0, results=2)
    total = request_tokens(messages, NO_TOOLS, 0)
    fitted = run(messages, total - 1, history=0)
    assert len(fitted.messages) == len(messages)
    assert [m.role for m in fitted.messages] == [m.role for m in messages]
    assert fitted.messages[2] == messages[2]  # the assistant's tool call is untouched
    assert fitted.messages[3].content == stub_for("tool")  # name unknown: a plain "tool"


def test_history_is_given_up_before_any_tool_result() -> None:
    messages = conversation(history=2, results=1)
    total = request_tokens(messages, NO_TOOLS, 0)
    fitted = run(messages, total - message_tokens(messages[1]), history=2)
    assert fitted.history_dropped == 1 and fitted.withdrawn_calls == ()


def test_a_result_already_as_small_as_a_stub_is_not_withdrawn_again() -> None:
    small = ChatMessage("tool", "{}", tool_call_id="call_0")
    messages = [
        ChatMessage("system", text(10)),
        ChatMessage("user", text(10)),
        ChatMessage("assistant", None, (ToolCall("call_0", "echo", "{}"),)),
        small,
    ]
    total = request_tokens(messages, NO_TOOLS, 0)
    with pytest.raises(ContextTooLarge):
        run(messages, total - 1, history=0, names={"call_0": "echo"})


def test_a_request_that_cannot_shrink_enough_is_refused_with_the_numbers() -> None:
    messages = conversation(history=2, results=2)
    floor = request_tokens([messages[0], messages[3], *messages[4:]], NO_TOOLS, 0)
    with pytest.raises(ContextTooLarge) as refused:
        run(messages, 10, history=2)
    assert refused.value.budget == 10 and refused.value.needed > 10
    assert "needs about" in str(refused.value) and floor > 10


def test_fitting_never_changes_what_it_was_given() -> None:
    messages = conversation(history=2, results=2)
    before = list(messages)
    stub0 = ChatMessage("tool", stub_for("tool"), tool_call_id="call_0")
    floor = request_tokens(
        [messages[0], messages[3], messages[4], stub0, *messages[6:]], NO_TOOLS, 0
    )
    fitted = run(messages, floor, history=2)  # needs both kinds of shrinking
    assert fitted.history_dropped == 2 and fitted.withdrawn_calls == ("call_0",)
    assert messages == before


def test_the_results_of_the_latest_round_are_never_replaced() -> None:
    messages = conversation(history=0, results=2)
    stub0 = ChatMessage("tool", stub_for("tool"), tool_call_id="call_0")
    floor = request_tokens([*messages[:5], stub0, *messages[6:]], NO_TOOLS, 0)
    assert run(messages, floor, history=0).withdrawn_calls == ("call_0",)  # the older one goes
    with pytest.raises(ContextTooLarge) as refused:
        run(messages, floor - 1, history=0)  # the newest would have to go: refused instead
    assert refused.value.needed == floor


def test_every_result_of_a_round_of_parallel_calls_is_kept() -> None:
    calls = (ToolCall("a", "echo", "{}"), ToolCall("b", "news", "{}"))
    messages = [
        ChatMessage("system", text(50)),
        ChatMessage("user", "question"),
        ChatMessage("assistant", None, calls),
        ChatMessage("tool", "a" + text(100), tool_call_id="a"),
        ChatMessage("tool", "b" + text(100), tool_call_id="b"),
    ]
    with pytest.raises(ContextTooLarge):
        run(messages, request_tokens(messages, NO_TOOLS, 0) - 1, history=0)
    whole = run(messages, request_tokens(messages, NO_TOOLS, 0), history=0)
    assert whole.withdrawn_calls == () and list(whole.messages) == messages


def test_an_answer_draft_and_notice_after_the_results_do_not_expose_them() -> None:
    # a regeneration appends the draft and a notice after the latest results; those results stay
    messages = [
        *conversation(history=0, results=2),
        ChatMessage("assistant", "a draft " + text(20)),
        ChatMessage("user", "[application notice] fix it"),
    ]
    stub0 = ChatMessage("tool", stub_for("tool"), tool_call_id="call_0")
    floor = request_tokens([*messages[:5], stub0, *messages[6:]], NO_TOOLS, 0)
    fitted = run(messages, floor, history=0)
    assert fitted.withdrawn_calls == ("call_0",)
    assert fitted.messages[7].content == messages[7].content  # the newest result, whole
    with pytest.raises(ContextTooLarge):
        run(messages, floor - 1, history=0)


def test_tool_schemas_are_part_of_what_must_fit() -> None:
    declaration = ToolDeclaration("t", "d" * 300, SCHEMA)
    messages = conversation(history=1, results=0)
    total = request_tokens(messages, [declaration], 0)
    fitted = fit(messages, [declaration], budget=total, reserved_output=0, history=1, tool_names={})
    assert fitted.history_dropped == 0
    smaller = fit(
        messages, [declaration], budget=total - 1, reserved_output=0, history=1, tool_names={}
    )
    assert smaller.history_dropped == 1
