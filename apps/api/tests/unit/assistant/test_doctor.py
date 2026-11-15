"""``assistant doctor`` (M10.129): each fixture gate passes on the real code AND turns to FAIL
when the guard it checks is broken. A gate that cannot fail proves nothing."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from trading_platform.assistant import doctor
from trading_platform.assistant.doctor import (
    Check,
    Context,
    State,
    exit_code,
    run_doctor,
)
from trading_platform.assistant.evidence import EvidenceLedger
from trading_platform.assistant.providers.base import LLMChunk, LLMResponse
from trading_platform.assistant.tools.registry import ToolRegistry
from trading_platform.assistant.verifier import UNCITED_CLAIM, AnswerCheck, Problem

NOW = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)


@pytest.fixture
def ctx(settings_factory) -> Context:  # type: ignore[no-untyped-def]
    return Context(session=None, settings=settings_factory(), now=NOW)  # type: ignore[arg-type]


async def run(check: Any, ctx: Context) -> Check:
    outcome = check(ctx)
    return await outcome if hasattr(outcome, "__await__") else outcome


FIXTURE_GATES = [
    doctor.check_provider_abstraction,
    doctor.check_streaming,
    doctor.check_tool_registry,
    doctor.check_tool_schema_validation,
    doctor.check_authorization,
    doctor.check_no_trading_tools,
    doctor.check_point_in_time_tools,
    doctor.check_evidence_ledger,
    doctor.check_context_budget,
    doctor.check_citation_verifier,
    doctor.check_prompt_isolation,
    doctor.check_secret_isolation,
    doctor.check_cancellation,
]


@pytest.mark.parametrize("gate", FIXTURE_GATES, ids=lambda g: g.__name__)
async def test_every_fixture_gate_passes_on_the_real_code(gate: Any, ctx: Context) -> None:
    result = await run(gate, ctx)
    assert result.state is State.PASS, result.detail
    assert result.detail  # a PASS says what it proved


# ---- each gate turns to FAIL when its guard is broken -------------------------------------------


async def test_a_streamed_reply_that_does_not_rebuild_the_whole_one_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Wrong:
        def __init__(self, model: str) -> None:
            self.model = model

        def add(self, chunk: LLMChunk) -> None: ...

        def result(self) -> LLMResponse:
            return LLMResponse(self.model, "something else", (), "stop")

    monkeypatch.setattr(doctor, "StreamAssembler", Wrong)
    result = await doctor.check_provider_abstraction(ctx)
    assert result.state is State.FAIL and "does not assemble" in result.detail


async def test_a_reply_that_arrives_in_one_piece_fails_the_streaming_gate(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    class OnePiece:
        def __init__(self, steps: Any) -> None: ...

        async def stream(self, request: Any) -> Any:
            yield LLMChunk(content="one two three")

    monkeypatch.setattr(doctor, "ScriptedProvider", OnePiece)
    result = await doctor.check_streaming(ctx)
    assert result.state is State.FAIL and "piece" in result.detail


def test_a_registry_with_a_tool_missing_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "_registry", lambda: ToolRegistry("empty"))
    result = doctor.check_tool_registry(ctx)
    assert result.state is State.FAIL and "neither built nor named" in result.detail


def test_a_registry_with_a_forbidden_tool_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = doctor._registry()  # noqa: SLF001
    fake = SimpleNamespace(
        names=(*real.names, "place_order"),
        get=lambda name: (
            real.get(name) if name in real.names else SimpleNamespace(risk_class="WRITE")
        ),
    )
    monkeypatch.setattr(doctor, "_registry", lambda: fake)
    result = doctor.check_tool_registry(ctx)
    assert result.state is State.FAIL
    assert "forbidden tools registered" in result.detail and "not read only" in result.detail


async def test_arguments_that_get_through_fail_the_schema_gate(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lets_everything_through(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(ok=True, reason=None)

    monkeypatch.setattr(doctor, "run_tool_call", lets_everything_through)
    result = await doctor.check_tool_schema_validation(ctx)
    assert result.state is State.FAIL
    assert "not a schema violation" in result.detail and "not UNKNOWN_TOOL" in result.detail


async def test_a_caller_who_gets_through_without_the_permission_fails_the_gate(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lets_everyone_in(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(ok=True, reason=None)

    monkeypatch.setattr(doctor, "run_tool_call", lets_everyone_in)
    result = await doctor.check_authorization(ctx)
    assert result.state is State.FAIL and result.detail.count("not UNAUTHORIZED") == 2


async def test_an_owner_who_is_refused_fails_the_gate(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuses_everyone(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(ok=False, reason=doctor.Reason.UNAUTHORIZED)

    monkeypatch.setattr(doctor, "run_tool_call", refuses_everyone)
    result = await doctor.check_authorization(ctx)
    assert result.state is State.FAIL and "the owner was refused" in result.detail


def test_a_forbidden_name_that_can_be_registered_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "ToolSpec", lambda **kwargs: SimpleNamespace(name=kwargs["name"]))
    result = doctor.check_no_trading_tools(ctx)
    assert result.state is State.FAIL and "could be registered" in result.detail


def test_a_replay_that_offers_a_tool_which_cannot_honour_the_moment_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = doctor._registry()  # noqa: SLF001
    fake = SimpleNamespace(names=real.names, available=lambda as_of, allowed: frozenset(real.names))
    monkeypatch.setattr(doctor, "_registry", lambda: fake)
    result = doctor.check_point_in_time_tools(ctx)
    assert result.state is State.FAIL and "cannot honour a point in time" in result.detail


def test_a_replay_that_offers_nothing_fails(ctx: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    real = doctor._registry()  # noqa: SLF001
    fake = SimpleNamespace(names=real.names, available=lambda as_of, allowed: frozenset())
    monkeypatch.setattr(doctor, "_registry", lambda: fake)
    result = doctor.check_point_in_time_tools(ctx)
    assert result.state is State.FAIL and "is not offered" in result.detail


def test_a_ledger_that_keeps_or_reuses_withdrawn_ids_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Forgetful(EvidenceLedger):
        def withdraw(self, call_ids: Any) -> tuple[str, ...]:
            return ()

    monkeypatch.setattr(doctor, "EvidenceLedger", Forgetful)
    result = doctor.check_evidence_ledger(ctx)
    assert result.state is State.FAIL
    assert "still valid" in result.detail or "given to something else" in result.detail


def test_a_budget_that_does_not_shrink_in_order_or_refuse_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    def changes_nothing(messages: Any, tools: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(withdrawn_calls=(), messages=tuple(messages))

    monkeypatch.setattr(doctor, "fit", changes_nothing)
    result = doctor.check_context_budget(ctx)
    assert result.state is State.FAIL
    assert "oldest tool result" in result.detail and "not refused" in result.detail


def test_a_verifier_that_accepts_everything_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "verify_answer", lambda *a, **k: AnswerCheck((), ()))
    result = doctor.check_citation_verifier(ctx)
    assert result.state is State.FAIL
    assert "never given" in result.detail and "no source" in result.detail


def test_a_verifier_that_refuses_general_knowledge_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        doctor, "verify_answer", lambda *a, **k: AnswerCheck((), (Problem(UNCITED_CLAIM, "x"),))
    )
    result = doctor.check_citation_verifier(ctx)
    assert result.state is State.FAIL and "general knowledge" in result.detail


def test_an_evidence_fence_that_outside_text_can_close_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "wrap_evidence", lambda tool, content: f"<x>{content}</x>")
    result = doctor.check_prompt_isolation(ctx)
    assert result.state is State.FAIL and "can close the evidence fence" in result.detail


def test_a_redaction_that_leaves_the_key_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "redact", lambda text, secrets=(): text)
    result = doctor.check_secret_isolation(ctx)
    assert result.state is State.FAIL and "not redacted" in result.detail


def test_a_configured_key_is_still_hidden_from_the_printed_settings(settings_factory) -> None:  # type: ignore[no-untyped-def]
    key = "nvapi-doctorconfiguredkey1234567890"
    context = Context(None, settings_factory(nvidia_api_key=key), NOW)  # type: ignore[arg-type]
    result = doctor.check_secret_isolation(context)
    assert result.state is State.PASS
    assert key not in repr(context.settings) and key not in result.detail


async def test_a_turn_that_cannot_be_stopped_fails(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Unstoppable:
        def __init__(self, *args: Any, **kwargs: Any) -> None: ...

        async def run(self, request: Any) -> Any:
            try:
                await __import__("asyncio").sleep(30)
            except __import__("asyncio").CancelledError:
                pass  # swallows the stop and records nothing
            yield None

    monkeypatch.setattr(doctor, "Orchestrator", Unstoppable)
    result = await doctor.check_cancellation(ctx)
    assert result.state is State.FAIL and "CANCELLED" in result.detail


# ---- gates that cannot run, and the report ----------------------------------------------------


def test_the_live_gates_say_they_were_not_run(settings_factory) -> None:  # type: ignore[no-untyped-def]
    off = doctor.check_nim_connectivity(Context(None, settings_factory(), NOW))  # type: ignore[arg-type]
    on = doctor.check_nim_connectivity(
        Context(None, settings_factory(nvidia_api_key="nvapi-doctorkey1234567890"), NOW)  # type: ignore[arg-type]
    )
    assert off.state is on.state is State.SKIPPED
    assert "no key is configured" in off.detail and "a key is configured" in on.detail
    assert "no live call has ever been made" in off.detail
    probe = doctor.check_capability_probe(Context(None, settings_factory(), NOW))  # type: ignore[arg-type]
    assert probe.state is State.SKIPPED and "never run against one" in probe.detail


def test_the_exit_code_is_non_zero_only_for_a_broken_rule() -> None:
    ok = Check("a", State.PASS)
    assert (
        exit_code(
            [ok, Check("b", State.WARN), Check("c", State.SKIPPED), Check("d", State.NOT_BUILT)]
        )
        == 0
    )
    assert exit_code([ok, Check("e", State.FAIL, "broken")]) == 1
    assert exit_code([]) == 0


async def test_the_report_lists_the_gates_in_the_spec_order_and_names_what_does_not_exist(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "check_conversations_private",
        "check_run_audit",
        "check_model_pinning",
        "check_context_snapshot",
        "check_point_in_time_data",
        "check_citations_stored",
    ):

        async def stored(context: Context, _name: str = name) -> Check:
            return Check(_name.removeprefix("check_").replace("_", " "), State.PASS, "stored")

        monkeypatch.setattr(doctor, name, stored)
    checks = await run_doctor(ctx)
    names = [c.name for c in checks]
    assert names[:4] == [
        "provider abstraction",
        "NVIDIA NIM connectivity",
        "configured model capability probe",
        "streaming",
    ]
    assert names.index("tool registry") < names.index("authorization") < names.index("cancellation")
    by_name = {c.name: c for c in checks}
    for missing in ("retrieval baseline", "telemetry", "temporal regression", "model eval"):
        assert (
            by_name[missing].state is State.NOT_BUILT
            and "does not exist yet" in by_name[missing].detail
        )
    assert by_name["UI/accessibility"].state is State.SKIPPED
    assert not any(c.state is State.FAIL for c in checks)


async def test_a_gate_that_crashes_is_a_failure_with_its_name(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "check_conversations_private",
        "check_run_audit",
        "check_model_pinning",
        "check_context_snapshot",
        "check_point_in_time_data",
        "check_citations_stored",
    ):

        async def crashes(context: Context) -> Check:
            raise RuntimeError("boom")

        crashes.__name__ = name  # the report names a crashed gate by its function
        monkeypatch.setattr(doctor, name, crashes)
    checks = await run_doctor(ctx)
    crashed = [c for c in checks if c.state is State.FAIL]
    assert {c.name for c in crashed} == {
        "conversations private",
        "run audit",
        "model pinning",
        "context snapshot",
        "point in time data",
        "citations stored",
    }
    assert all("the check itself crashed" in c.detail and "boom" in c.detail for c in crashed)
    assert exit_code(checks) == 1
