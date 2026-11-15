"""M10.31-M10.32 in the orchestrator: a request is never bigger than its budget class allows.

Before every request to the model the orchestrator estimates what it is about to send and, if that
is over the budget of the turn's class, leaves out the OLDEST conversation first and then the OLDEST
tool results (each replaced by a stub that says so, because every tool call needs its answer). What
the model can no longer see it can no longer cite. A request that cannot be made to fit ends the
turn with a named failure and the user is asked to narrow the question.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Mapping
from typing import Any

import pytest

from tests.unit.assistant.test_orchestrator import NOW, say, turn
from trading_platform.assistant import prompts
from trading_platform.assistant.context import (
    BUDGET_TOKENS,
    DEEP_ANALYSIS,
    DEFAULT_OUTPUT_TOKENS,
    FAST_ANALYSIS,
    message_tokens,
    request_tokens,
    stub_for,
)
from trading_platform.assistant.evidence import Citable
from trading_platform.assistant.orchestrator import (
    TOO_LARGE_MESSAGE,
    TRIMMED_CODE,
    Orchestrator,
)
from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMRequest,
    LLMResponse,
    ToolCall,
)
from trading_platform.assistant.providers.fake import ScriptedProvider
from trading_platform.assistant.runs import (
    FailureCode,
    InMemoryRecorder,
    MessageCompleted,
    RunEvent,
    RunFailed,
    RunRecord,
    RunStatus,
    TurnRequest,
    Warning,
)
from trading_platform.assistant.tools.loop_guard import LoopGuard
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry, ToolSpec
from trading_platform.core.clock import FrozenClock

BLOB_PARAMS = {
    "type": "object",
    "properties": {
        "n": {"type": "integer", "minimum": 1, "maximum": 20000},
        "key": {"type": "string", "maxLength": 20},
    },
    "required": ["n"],
    "additionalProperties": False,
}
BIG = 3000  # characters of a result big enough to matter (about 1000 tokens)
EXTRACTORS = {"blob": lambda body: [Citable((), "blob", body["id"], title=f"Blob {body['id']}")]}


def blob(n: int, key: str = "a") -> LLMResponse:
    """The model asks for one block. Call ids are unique across the run, as a provider's are."""

    n_call = next(_calls)
    arguments = f'{{"n": {n}, "key": "{key}"}}'
    return LLMResponse("m", None, (ToolCall(f"call_{n_call}", "blob", arguments),), "tool_calls")


_calls = itertools.count(1)


class Rig:
    def __init__(self, *steps: Any, budgets: Mapping[str, int] | None = None, **over: Any) -> None:
        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            key = arguments.get("key", "a")
            return {"id": f"blob-{key}", "data": "x" * arguments["n"]}

        self.registry = ToolRegistry("budget-1")
        self.registry.register(
            ToolSpec(
                name="blob",
                version="1.0.0",
                description="Returns a block of text.",
                parameters=BLOB_PARAMS,
                execute=run,
                timeout_ms=1000,
                max_result_bytes=30_000,
            )
        )
        self.provider = ScriptedProvider(steps)
        self.recorder = InMemoryRecorder()
        self.orchestrator = Orchestrator(
            self.provider,
            self.registry,
            self.recorder,
            clock=FrozenClock(NOW),
            extractors=EXTRACTORS,
            require_grounding=over.pop("require_grounding", False),
            **({"budgets": budgets} if budgets is not None else {}),
            **over,
        )

    async def play(self, request: TurnRequest | None = None) -> list[RunEvent]:
        return [event async for event in self.orchestrator.run(request or turn())]

    @property
    def record(self) -> RunRecord:
        (record,) = self.recorder.records
        return record

    def tokens_of(self, request: LLMRequest) -> int:
        return request_tokens(request.messages, request.tools, DEFAULT_OUTPUT_TOKENS)


def trimmed(events: list[RunEvent]) -> list[Warning]:
    return [e for e in events if isinstance(e, Warning) and e.code == TRIMMED_CODE]


def id_of(response: LLMResponse) -> str:
    return response.tool_calls[0].id


def tool_messages(request: LLMRequest) -> list[ChatMessage]:
    return [m for m in request.messages if m.role == "tool"]


def is_stub(message: ChatMessage) -> bool:
    return message.content == stub_for("blob")


async def measured(*steps: Any) -> list[int]:
    """The estimate of each request of a script when the budget is not a limit."""

    rig = Rig(*steps)
    await rig.play()
    return [rig.tokens_of(r) for r in rig.provider.requests]


# ---- within the budget --------------------------------------------------------------------------


async def test_a_request_within_its_budget_is_sent_whole_and_nothing_is_said() -> None:
    rig = Rig(blob(BIG), say("Done."))
    events = await rig.play()
    assert trimmed(events) == []
    assert not any(is_stub(m) for m in tool_messages(rig.provider.requests[1]))
    assert (rig.record.history_dropped, rig.record.results_omitted) == (0, 0)
    assert rig.record.status is RunStatus.COMPLETED


async def test_the_budget_is_the_turns_class_not_the_largest_there_is() -> None:
    assert BUDGET_TOKENS[FAST_ANALYSIS] < BUDGET_TOKENS[DEEP_ANALYSIS]
    rig = Rig(say("ok"))
    assert rig.orchestrator.budgets is BUDGET_TOKENS
    assert turn().budget_class == FAST_ANALYSIS


def test_a_turn_names_a_real_budget_class() -> None:
    with pytest.raises(ValueError, match="budget class"):
        turn(budget_class="EVERYTHING")
    assert turn(budget_class=DEEP_ANALYSIS).budget_class == DEEP_ANALYSIS


async def test_the_deeper_class_gets_the_deeper_budget() -> None:
    first, *_ = await measured(say("ok"))
    budgets = {FAST_ANALYSIS: first - 1, DEEP_ANALYSIS: first + 5000}  # fast cannot even start
    refused = Rig(say("ok"), budgets=budgets)
    assert isinstance(next(e for e in await refused.play() if isinstance(e, RunFailed)), RunFailed)
    allowed = Rig(say("ok"), budgets=budgets)
    events = await allowed.play(turn(budget_class=DEEP_ANALYSIS))
    assert isinstance(events[-1], MessageCompleted)


# ---- the oldest conversation goes first ---------------------------------------------------------


def exchange(n: int) -> tuple[ChatMessage, ChatMessage]:
    return ChatMessage("user", f"question {n} " + "q" * 600), ChatMessage(
        "assistant", f"answer {n} " + "a" * 600
    )


async def test_over_budget_the_oldest_conversation_is_left_out_first() -> None:
    history = (*exchange(1), *exchange(2))
    question = turn(history=history)
    request = turn(history=history[2:])
    probe = Rig(say("ok"))
    await probe.play(request)
    budget = probe.tokens_of(probe.provider.requests[0])  # exactly the newest exchange fits
    rig = Rig(say("ok"), budgets={FAST_ANALYSIS: budget})
    events = await rig.play(question)
    (sent,) = rig.provider.requests
    assert [m.role for m in sent.messages] == ["system", "user", "assistant", "user"]
    assert [m.content for m in sent.messages[1:3]] == [m.content for m in history[2:]]
    assert sent.messages[-1].content == question.question
    (warning,) = trimmed(events)
    assert "left out" in warning.message and rig.record.history_dropped == 2
    assert isinstance(events[-1], MessageCompleted)


async def test_a_conversation_that_fits_is_kept_in_full() -> None:
    history = (*exchange(1), *exchange(2))
    rig = Rig(say("ok"))
    events = await rig.play(turn(history=history))
    assert len(rig.provider.requests[0].messages) == 2 + len(history)
    assert trimmed(events) == []


# ---- then the oldest tool results, replaced by a stub -------------------------------------------


async def test_over_budget_the_oldest_tool_result_becomes_a_stub_and_the_newest_stays() -> None:
    script = (blob(BIG, "one"), blob(BIG, "two"), say("Done."))
    estimates = await measured(*script)
    rig = Rig(*script, budgets={FAST_ANALYSIS: estimates[2] - 500})
    events = await rig.play()
    third = rig.provider.requests[2]
    first, second = tool_messages(third)
    assert is_stub(first) and first.tool_call_id == id_of(script[0])
    assert not is_stub(second) and "blob-two" in (second.content or "")
    assert rig.tokens_of(third) <= estimates[2] - 500
    assert len(trimmed(events)) == 1 and rig.record.results_omitted == 1
    assert rig.record.status is RunStatus.COMPLETED


async def test_a_result_is_replaced_whole_never_cut_in_the_middle() -> None:
    script = (blob(BIG, "one"), blob(BIG, "two"), say("Done."))
    estimates = await measured(*script)
    rig = Rig(*script, budgets={FAST_ANALYSIS: estimates[2] - 1})
    await rig.play()
    for message in tool_messages(rig.provider.requests[2]):
        content = message.content or ""
        assert is_stub(message) or (
            "x" * BIG in content and content.endswith("</external_evidence>")
        )


async def test_every_tool_call_keeps_its_answer_when_a_result_is_left_out() -> None:
    script = (blob(BIG, "one"), blob(BIG, "two"), say("Done."))
    estimates = await measured(*script)
    rig = Rig(*script, budgets={FAST_ANALYSIS: estimates[2] - 500})
    await rig.play()
    third = rig.provider.requests[2]
    asked = [c.id for m in third.messages for c in m.tool_calls]
    assert asked == [m.tool_call_id for m in tool_messages(third)]
    assert asked == [id_of(script[0]), id_of(script[1])]


async def test_a_result_left_out_stays_left_out_in_the_later_requests() -> None:
    script = (
        blob(BIG, "one"),
        blob(BIG, "two"),
        blob(BIG, "three"),
        say("Done."),
    )
    estimates = await measured(*script)
    rig = Rig(*script, budgets={FAST_ANALYSIS: estimates[2] - 500})
    events = await rig.play()
    fourth = rig.provider.requests[3]
    assert [is_stub(m) for m in tool_messages(fourth)] == [True, True, False]
    assert rig.record.results_omitted == 2 and len(trimmed(events)) == 2  # said when it happens


# ---- what is left out cannot be cited -----------------------------------------------------------


async def test_the_model_may_not_cite_what_it_can_no_longer_see() -> None:
    script = (
        blob(BIG, "one"),
        blob(BIG, "two"),
        say("The first block says so [E1]."),  # E1 is the block that was left out
        say("I could not use the first block."),
    )
    estimates = await measured(*script[:3], say("x"))
    rig = Rig(*script, budgets={FAST_ANALYSIS: estimates[2] - 500}, require_grounding=True)
    events = await rig.play()
    assert rig.record.regenerations == 1
    assert rig.record.rejected_drafts == ["The first block says so [E1]."]
    assert [e.evidence_id for e in rig.record.evidence] == ["E2"]
    done = events[-1]
    assert isinstance(done, MessageCompleted) and done.content == "I could not use the first block."


async def test_the_model_may_cite_what_it_still_sees() -> None:
    script = (
        blob(BIG, "one"),
        blob(BIG, "two"),
        say("The second block says so [E2]."),
    )
    estimates = await measured(*script[:2], say("x"))
    rig = Rig(*script, budgets={FAST_ANALYSIS: estimates[2] - 500}, require_grounding=True)
    events = await rig.play()
    done = events[-1]
    assert isinstance(done, MessageCompleted) and done.insufficient_evidence is False
    assert [c.evidence_id for c in done.citations] == ["E2"]


async def test_a_thing_shown_again_in_a_later_result_stays_citable() -> None:
    # both calls return the same object (E1); the first result is left out but the second shows it
    script = (
        blob(BIG, "same"),
        blob(BIG + 1, "same"),
        say("It says so [E1]."),
    )
    estimates = await measured(*script[:2], say("x"))
    rig = Rig(*script, budgets={FAST_ANALYSIS: estimates[2] - 500}, require_grounding=True)
    events = await rig.play()
    assert rig.record.results_omitted == 1
    done = events[-1]
    assert isinstance(done, MessageCompleted) and [c.evidence_id for c in done.citations] == ["E1"]
    assert rig.record.regenerations == 0


# ---- when nothing more can be given up ----------------------------------------------------------


async def test_a_question_that_cannot_fit_ends_the_turn_before_the_model_is_asked() -> None:
    rig = Rig(say("never sent"), budgets={FAST_ANALYSIS: 100})
    events = await rig.play(turn(question="what " * 300))
    assert [e.type for e in events] == ["run.started", "run.failed"]
    failed = events[-1]
    assert isinstance(failed, RunFailed)
    assert failed.code == FailureCode.CONTEXT_TOO_LARGE == "AI_CONTEXT_TOO_LARGE"
    assert failed.message == TOO_LARGE_MESSAGE and "Narrow" in failed.message
    assert rig.provider.requests == []
    assert (rig.record.status, rig.record.error_code) == (
        RunStatus.FAILED,
        FailureCode.CONTEXT_TOO_LARGE,
    )


async def test_a_newest_result_too_big_for_the_budget_ends_the_turn_with_the_same_failure() -> None:
    script = (blob(BIG), say("never sent"))
    first, second = await measured(blob(BIG), say("x"))
    rig = Rig(*script, budgets={FAST_ANALYSIS: second - 500})  # the result alone does not fit
    events = await rig.play()
    assert [e.type for e in events][-2:] == ["tool.completed", "run.failed"]
    assert isinstance(events[-1], RunFailed) and events[-1].code == "AI_CONTEXT_TOO_LARGE"
    assert len(rig.provider.requests) == 1  # the second request was never made
    assert first < second


async def test_the_history_alone_never_makes_a_question_fail() -> None:
    # a very long conversation costs the conversation, not the question
    history = tuple(m for n in range(1, 120) for m in exchange(n))
    rig = Rig(say("ok"))
    events = await rig.play(turn(history=history))
    assert isinstance(events[-1], MessageCompleted)
    assert rig.record.history_dropped > 0
    sent = rig.provider.requests[0]
    assert sent.messages[0].content == prompts.system_policy(as_of=None)
    assert sent.messages[-1].content == "How is it doing?"
    assert rig.tokens_of(sent) <= BUDGET_TOKENS[FAST_ANALYSIS]


# ---- the budget follows the turn through its rounds ---------------------------------------------


async def test_the_room_kept_for_the_answer_is_the_one_the_turn_asked_for() -> None:
    probe = Rig(say("ok"))
    await probe.play()
    sent = probe.provider.requests[0]
    with_ten = request_tokens(sent.messages, sent.tools, 10)
    assert with_ten < probe.tokens_of(sent)  # the default room is larger than ten tokens
    rig = Rig(say("ok"), budgets={FAST_ANALYSIS: with_ten})
    events = await rig.play(turn(max_output_tokens=10))
    assert isinstance(events[-1], MessageCompleted) and trimmed(events) == []
    refused = Rig(say("ok"), budgets={FAST_ANALYSIS: with_ten})
    assert isinstance((await refused.play())[-1], RunFailed)  # the default room does not fit


async def test_history_given_up_in_one_round_is_not_counted_again_in_the_next() -> None:
    # some history is kept in round one; the big result of round two then needs all of the rest
    # and still does not fit: the turn is refused, and the question is not cut to make room
    probe = Rig(blob(BIG), say("x"))
    await probe.play()
    second_round = probe.tokens_of(probe.provider.requests[1])
    rig = Rig(blob(BIG), say("never sent"), budgets={FAST_ANALYSIS: second_round - 1})
    events = await rig.play(turn(history=(*exchange(1), *exchange(2), *exchange(3))))
    assert isinstance(events[-1], RunFailed) and events[-1].code == FailureCode.CONTEXT_TOO_LARGE
    assert len(rig.provider.requests) == 1
    assert rig.record.history_dropped == 1  # round one's; the refused round changed nothing


async def test_history_dropped_over_several_rounds_is_added_up() -> None:
    history = (*exchange(1), *exchange(2))
    each = message_tokens(history[0])
    probe = Rig(blob(1200), say("x"))
    await probe.play()
    base = request_tokens(probe.provider.requests[0].messages, probe.provider.requests[0].tools, 0)
    reserved = DEFAULT_OUTPUT_TOKENS
    budget = base + reserved + int(2.5 * each)  # two messages of history fit, four do not
    rig = Rig(blob(1200), say("Done."), budgets={FAST_ANALYSIS: budget})
    events = await rig.play(turn(history=history))
    assert isinstance(events[-1], MessageCompleted), events[-1]
    assert [len(r.messages) for r in rig.provider.requests] == [4, 4]
    first_round_roles = [m.role for m in rig.provider.requests[0].messages]
    assert first_round_roles == ["system", "user", "assistant", "user"]  # two of four were kept
    assert [m.role for m in rig.provider.requests[1].messages] == [
        "system",
        "user",
        "assistant",
        "tool",
    ]
    assert rig.record.history_dropped == 4 and len(trimmed(events)) == 2


async def test_tool_schemas_stop_counting_once_the_tools_are_switched_off() -> None:
    # after the loop bound the model is offered no tools, so their schemas weigh nothing
    script = (blob(BIG, "one"), blob(BIG, "two"), say("Done."))
    guard = {"new_guard": lambda: LoopGuard(max_rounds=1)}
    probe = Rig(*script, **guard)
    await probe.play()
    last_request = probe.provider.requests[2]
    assert last_request.tools == ()
    fits_exactly = request_tokens(last_request.messages, (), DEFAULT_OUTPUT_TOKENS)
    assert fits_exactly < probe.tokens_of(last_request) or last_request.tools == ()
    rig = Rig(*script, budgets={FAST_ANALYSIS: fits_exactly}, **guard)
    events = await rig.play()
    assert isinstance(events[-1], MessageCompleted) and trimmed(events) == []
    assert not any(is_stub(m) for m in tool_messages(rig.provider.requests[2]))


async def test_a_request_that_cannot_fit_is_logged_without_what_was_asked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "my-private-question " * 40
    rig = Rig(say("never sent"), budgets={FAST_ANALYSIS: 100})
    with caplog.at_level(logging.WARNING, logger="trading_platform.assistant"):
        await rig.play(turn(question=secret))
    (line,) = [r.getMessage() for r in caplog.records if "needs about" in r.getMessage()]
    assert str(rig.record.run_id) in line and "budget is 100" in line
    assert "private" not in line
