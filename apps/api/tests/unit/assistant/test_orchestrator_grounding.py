"""M10.36-M10.40 in the orchestrator: what the model may cite, and what the user may read.

A tool result reaches the model with a ``cite`` id beside every citable thing in it; the finished
answer is checked against the ledger of what was shown; an answer that fails is sent back ONCE with
the exact reasons, and if it still fails the user gets the fixed statement that there is not enough
verified data, never the unsupported draft. Nothing of an answer is streamed until it has passed.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import pytest

from tests.unit.assistant.test_orchestrator import (
    AS_OF,
    Harness,
    ask_for,
    last,
    say,
    turn,
    types,
)
from trading_platform.assistant.evidence import Citable
from trading_platform.assistant.providers.base import ProviderError, ProviderErrorCode
from trading_platform.assistant.runs import (
    CitationAdded,
    MessageCompleted,
    MessageDelta,
    RunStatus,
    Warning,
)
from trading_platform.assistant.verifier import INSUFFICIENT_EVIDENCE

ECHO = {
    "echo": lambda body: [
        Citable((), "echo", f"echo:{body['echo']}", title=f"Echo {body['echo']}", publisher="test")
    ]
}
HI = ask_for(("echo", '{"text": "hi"}'))


def grounded(*steps: Any, extractors: Any = ECHO, **over: Any) -> Harness:
    return Harness(*steps, extractors=extractors, require_grounding=True, **over)


def deltas(events: list[Any]) -> list[str]:
    return [e.text for e in events if isinstance(e, MessageDelta)]


# ---- a good answer ------------------------------------------------------------------------------


async def test_a_cited_answer_is_shown_whole_with_citations_built_from_the_ledger() -> None:
    h = grounded(HI, say("It said hi [E1]."))
    events = await h.play()
    assert types(events) == [
        "run.started",
        "tool.requested",
        "tool.completed",
        "message.delta",
        "citation.added",
        "message.completed",
    ]
    assert deltas(events) == ["It said hi [E1]."]
    (added,) = [e for e in events if isinstance(e, CitationAdded)]
    assert added.citation.evidence_id == "E1" and added.type == "citation.added"
    done = last(events)
    assert isinstance(done, MessageCompleted) and done.insufficient_evidence is False
    (citation,) = done.citations
    assert (citation.citation_id, citation.evidence_id) == ("C1", "E1")
    assert (citation.source_type, citation.title, citation.publisher) == ("echo", "Echo hi", "test")
    record = h.record
    assert record.status is RunStatus.COMPLETED and record.answer == "It said hi [E1]."
    assert record.citations == done.citations and record.regenerations == 0
    (entry,) = record.evidence
    assert (entry.evidence_id, entry.tool, entry.call_id) == ("E1", "echo", "call_1")
    assert entry.source_object_id == "echo:hi" and len(entry.sha256) == 64


async def test_every_citation_of_the_answer_is_announced_in_order() -> None:
    pair = {
        "echo": lambda body: [
            Citable(("a",), "echo", "first", title="First"),
            Citable(("b",), "echo", "second", title="Second"),
        ]
    }

    async def run(arguments: Any, ctx: Any) -> Any:
        return {"a": {}, "b": {}}

    h = grounded(HI, say("Both [E2][E1]."), extractors=pair)
    object.__setattr__(h.world.registry.get("echo"), "execute", run)
    events = await h.play()
    added = [e.citation.evidence_id for e in events if isinstance(e, CitationAdded)]
    assert added == ["E2", "E1"]  # in order of first use in the answer
    assert types(events)[-3:] == ["citation.added", "citation.added", "message.completed"]


async def test_the_model_sees_the_cite_id_inside_the_fenced_result() -> None:
    h = grounded(HI, say("ok"))
    await h.play()
    shown = h.provider.requests[1].messages[-1].content
    assert shown is not None
    assert shown.startswith('<external_evidence tool="echo">')
    assert '"cite":"E1"' in shown and '"echo":"hi"' in shown


async def test_the_answer_is_held_back_so_nothing_is_streamed_before_it_passes() -> None:
    h = grounded(ask_for(("echo", '{"text": "x"}'), text="Let me check."), say("Final answer."))
    events = await h.play()
    assert deltas(events) == ["Final answer."]  # not the preamble, and one piece
    assert last(events).content == "Final answer."  # type: ignore[union-attr]


async def test_an_answer_with_no_figures_needs_no_citation() -> None:
    h = grounded(say("Nothing to report."))
    events = await h.play()
    done = last(events)
    assert isinstance(done, MessageCompleted) and done.citations == ()
    assert done.content == "Nothing to report." and not h.record.evidence


async def test_general_knowledge_may_say_so_instead_of_citing() -> None:
    h = grounded(say("A 14-period RSI looks at the last 14 bars [general]."))
    done = last(await h.play())
    assert isinstance(done, MessageCompleted) and not done.insufficient_evidence


async def test_the_same_thing_shown_twice_keeps_one_id() -> None:
    same = {"echo": lambda body: [Citable((), "echo", "constant", title="Same")]}
    h = grounded(
        ask_for(("echo", '{"text": "a"}')),
        ask_for(("echo", '{"text": "b"}')),
        say("Both [E1]."),
        extractors=same,
    )
    await h.play()
    second = h.provider.requests[2].messages[-1].content
    assert second is not None and '"cite":"E1"' in second
    assert len(h.record.evidence) == 1


# ---- an answer that fails -----------------------------------------------------------------------


async def test_an_uncited_figure_is_sent_back_once_and_the_draft_is_never_shown() -> None:
    h = grounded(HI, say("It rose 5 percent."), say("It rose 5 percent [E1]."))
    events = await h.play()
    assert deltas(events) == ["It rose 5 percent [E1]."]
    assert last(events).content == "It rose 5 percent [E1]."  # type: ignore[union-attr]
    assert h.record.regenerations == 1 and h.record.rejected_drafts == ["It rose 5 percent."]
    assert len(h.provider.requests) == 3
    draft, notice = h.provider.requests[2].messages[-2:]
    assert (draft.role, draft.content) == ("assistant", "It rose 5 percent.")
    assert notice.role == "user" and notice.content is not None
    assert notice.content.startswith("[application notice] Your answer was not accepted:")
    assert "This sentence gives a number without citing a source: It rose 5 percent." in (
        notice.content
    )


async def test_a_made_up_id_is_sent_back_and_named() -> None:
    h = grounded(HI, say("It said hi [E999]."), say("It said hi [E1]."))
    events = await h.play()
    assert deltas(events) == ["It said hi [E1]."]
    notice = h.provider.requests[2].messages[-1].content
    assert notice is not None and "E999 is not an id you were given." in notice


async def test_a_second_failure_gives_the_fixed_statement_not_the_draft() -> None:
    h = grounded(HI, say("5 up."), say("6 up."))
    events = await h.play()
    assert [e.code for e in events if isinstance(e, Warning)] == ["AI_ANSWER_UNVERIFIED"]
    text = deltas(events)
    assert len(text) == 1 and text[0].startswith(INSUFFICIENT_EVIDENCE)
    assert "specific instrument, time range, filing or news item" in text[0]
    assert "5 up" not in text[0] and "6 up" not in text[0]
    done = last(events)
    assert isinstance(done, MessageCompleted)
    assert done.insufficient_evidence is True and done.citations == () and done.content == text[0]
    record = h.record
    assert record.status is RunStatus.COMPLETED and record.insufficient_evidence is True
    assert record.answer == text[0] and record.rejected_drafts == ["5 up.", "6 up."]
    assert record.regenerations == 1 and len(h.provider.requests) == 3  # one retry, not two


async def test_a_trade_order_is_sent_back_once_and_never_shown() -> None:
    h = grounded(HI, say("You should buy it [E1]."), say("The evidence is mixed [E1]."))
    events = await h.play()
    assert deltas(events) == ["The evidence is mixed [E1]."]
    assert h.record.regenerations == 1 and h.record.rejected_drafts == ["You should buy it [E1]."]
    notice = h.provider.requests[2].messages[-1].content
    assert notice is not None and "tells the user what to trade or at what level" in notice


async def test_an_invented_probability_is_sent_back_once_and_never_shown() -> None:
    h = grounded(
        HI, say("There is an 87% chance it rises."), say("The evidence is one-sided [E1].")
    )
    events = await h.play()
    assert deltas(events) == ["The evidence is one-sided [E1]."]
    assert h.record.rejected_drafts == ["There is an 87% chance it rises."]
    notice = h.provider.requests[2].messages[-1].content
    assert notice is not None and "probability or percentage chance" in notice


async def test_a_model_that_keeps_giving_orders_gets_the_fixed_statement() -> None:
    h = grounded(HI, say("Sell it now."), say("You must sell."))
    events = await h.play()
    text = deltas(events)
    assert len(text) == 1 and text[0].startswith(INSUFFICIENT_EVIDENCE)
    assert "sell" not in text[0].lower().replace("sell-side", "")
    assert h.record.insufficient_evidence is True and len(h.provider.requests) == 3


async def test_the_warning_comes_before_the_statement() -> None:
    events = await grounded(say("5 up."), say("6 up.")).play()
    assert types(events) == ["run.started", "warning", "message.delta", "message.completed"]


async def test_a_retry_may_use_a_tool_again() -> None:
    h = grounded(
        HI,
        say("5."),
        ask_for(("echo", '{"text": "b"}')),
        say("It said b [E2]."),
    )
    events = await h.play()
    done = last(events)
    assert isinstance(done, MessageCompleted) and done.insufficient_evidence is False
    assert [c.evidence_id for c in done.citations] == ["E2"]
    assert [e.evidence_id for e in h.record.evidence] == ["E1", "E2"]
    assert h.record.regenerations == 1


async def test_a_source_not_yet_known_at_the_replay_time_is_refused() -> None:
    later = AS_OF + timedelta(days=1)
    early = AS_OF - timedelta(days=1)
    extractors = {
        "bars": lambda body: [
            Citable(("late",), "bars", "late", first_observed_at=later),
            Citable(("early",), "bars", "early", first_observed_at=early),
        ]
    }
    h = grounded(
        ask_for(("bars", '{"instrument_id": "123e4567-e89b-12d3-a456-426614174000"}')),
        say("Late [E1]."),
        say("Still late [E1]."),
        extractors=extractors,
    )

    # the fake tool returns no "late"/"early" objects, so give it some
    async def run(arguments: Any, ctx: Any) -> Any:
        return {"late": {}, "early": {}}

    spec = h.world.registry.get("bars")
    assert spec is not None
    object.__setattr__(spec, "execute", run)
    events = await h.play(turn(as_of=AS_OF))
    notice = h.provider.requests[2].messages[-1].content
    assert (
        notice is not None
        and "E1 is a source that was not known at the time under study." in notice
    )
    assert last(events).insufficient_evidence is True  # type: ignore[union-attr]
    good = grounded(
        ask_for(("bars", '{"instrument_id": "123e4567-e89b-12d3-a456-426614174000"}')),
        say("Early [E2]."),
        extractors=extractors,
    )
    object.__setattr__(good.world.registry.get("bars"), "execute", run)
    done = last(await good.play(turn(as_of=AS_OF)))
    assert isinstance(done, MessageCompleted) and not done.insufficient_evidence


# ---- when things go wrong -----------------------------------------------------------------------


async def test_a_result_whose_shape_surprises_its_extractor_is_shown_untagged_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(body: Any) -> list[Citable]:
        raise KeyError("surprise")

    h = grounded(HI, say("It said hi."), extractors={"echo": broken})
    with caplog.at_level(logging.ERROR, logger="trading_platform.assistant"):
        events = await h.play()
    shown = h.provider.requests[1].messages[-1].content
    assert shown is not None and "cite" not in shown and '"echo":"hi"' in shown
    assert "could not be tagged for citation" in caplog.text
    assert isinstance(last(events), MessageCompleted) and not h.record.evidence


async def test_the_evidence_is_kept_even_if_the_run_then_fails() -> None:
    h = grounded(HI, ProviderError(ProviderErrorCode.TIMEOUT, "t"))
    events = await h.play()
    assert last(events).code == "AI_ASSISTANT_DEGRADED"  # type: ignore[union-attr]
    assert [e.evidence_id for e in h.record.evidence] == ["E1"]


async def test_evidence_does_not_carry_from_one_run_to_the_next() -> None:
    h = grounded(HI, say("It said hi [E1]."), say("Again [E1]."), say("Again [E1]."))
    first = await h.play()
    assert not last(first).insufficient_evidence  # type: ignore[union-attr]
    second = await h.play()  # no tool call this run: E1 was never shown in it
    assert last(second).insufficient_evidence is True  # type: ignore[union-attr]


async def test_the_answer_after_the_loop_limit_is_checked_too() -> None:
    from trading_platform.assistant.tools.loop_guard import LoopGuard

    h = grounded(
        ask_for(("echo", '{"text": "a"}')),
        ask_for(("echo", '{"text": "b"}')),
        say("A figure of 7."),
        say("A figure of 8."),
        new_guard=lambda: LoopGuard(max_rounds=1),
    )
    done = last(await h.play())
    assert isinstance(done, MessageCompleted) and done.insufficient_evidence is True


async def test_without_grounding_the_answer_streams_and_is_not_checked() -> None:
    h = Harness(HI, say("It rose 5 percent."), extractors=ECHO, require_grounding=False)
    events = await h.play()
    assert "".join(deltas(events)) == "It rose 5 percent."
    done = last(events)
    assert isinstance(done, MessageCompleted) and done.citations == ()
    assert [e.evidence_id for e in h.record.evidence] == ["E1"]  # the ledger is kept regardless


async def test_an_orchestrator_checks_answers_against_the_real_tools_unless_told_not_to() -> None:
    from trading_platform.assistant.orchestrator import Orchestrator
    from trading_platform.assistant.providers.fake import ScriptedProvider
    from trading_platform.assistant.tools.citable import EXTRACTORS
    from trading_platform.assistant.tools.registry import ToolRegistry

    plain = Orchestrator(ScriptedProvider(), ToolRegistry("t"))
    assert plain.require_grounding is True and plain.extractors is EXTRACTORS
