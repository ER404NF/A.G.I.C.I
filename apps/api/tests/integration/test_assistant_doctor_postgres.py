"""The stored-data gates of ``assistant doctor`` on real PostgreSQL (M10.129).

Each gate must pass on honest data AND fail when the rule it guards is broken, so the broken data is
made here on purpose, sometimes after dropping the constraint that would normally refuse it.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from tests.integration.conftest import Factory
from tests.integration.test_assistant_conversations_postgres import (
    at,
    entry,
    exchange,
    make_user,
    new_conversation,
    record,
    trace,
)
from trading_platform.assistant import doctor
from trading_platform.assistant.doctor import Check, Context, State
from trading_platform.assistant.persistence.models import AiMessage
from trading_platform.assistant.persistence.store import ConversationStore
from trading_platform.assistant.runs import RunStatus

DB_GATES = [
    doctor.check_conversations_private,
    doctor.check_run_audit,
    doctor.check_model_pinning,
    doctor.check_context_snapshot,
    doctor.check_point_in_time_data,
    doctor.check_citations_stored,
]


async def gate(factory: Factory, settings: Any, check: Any) -> Check:
    async with factory() as session:
        result: Check = await check(Context(session, settings, at(0)))
    return result


async def save(factory: Factory, *runs: Any) -> None:
    async with factory() as session:
        store = ConversationStore(session)
        for run in runs:
            await store.save_run(run)
        await session.commit()


async def sql(factory: Factory, statement: str, **params: Any) -> None:
    async with factory() as session:
        await session.execute(text(statement), params)
        await session.commit()


# ---- honest data ------------------------------------------------------------------------------


@pytest.mark.parametrize("check", DB_GATES, ids=lambda c: c.__name__)
async def test_an_empty_database_passes_every_stored_data_gate(
    factory: Factory, settings_factory: Any, check: Any
) -> None:
    result = await gate(factory, settings_factory(), check)
    assert result.state is State.PASS, result.detail
    assert "0 " in result.detail


async def test_honest_conversations_and_runs_pass_and_are_counted(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    cited = [{"citation_id": "C1", "evidence_id": "E1"}]
    await exchange(factory, user, conversation, minute=1, citations=cited)
    await save(
        factory,
        record(
            user, as_of=at(5), context_snapshot={"chart": {"visible_to": "2026-10-20T09:04:00Z"}}
        ),
    )
    settings = settings_factory()
    results = {c.__name__: await gate(factory, settings, c) for c in DB_GATES}
    assert all(r.state is State.PASS for r in results.values()), results
    assert "1 conversation(s), 2 message(s)" in results["check_conversations_private"].detail
    assert "2 run(s) and 2 tool call(s)" in results["check_run_audit"].detail
    assert "1 stored snapshot(s)" in results["check_context_snapshot"].detail
    assert "1 stored citation(s)" in results["check_citations_stored"].detail


# ---- privacy ----------------------------------------------------------------------------------


async def test_a_database_that_has_lost_a_privacy_constraint_fails(
    factory: Factory, settings_factory: Any
) -> None:
    await sql(factory, "ALTER TABLE ai_messages DROP CONSTRAINT fk_ai_messages_run_user")
    result = await gate(factory, settings_factory(), doctor.check_conversations_private)
    assert result.state is State.FAIL
    assert "fk_ai_messages_run_user missing" in result.detail
    assert "fk_ai_runs_conversation_user" not in result.detail  # only the missing one is named


async def test_a_message_in_another_users_conversation_fails(
    factory: Factory, settings_factory: Any
) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    mine = await new_conversation(factory, alice)
    await sql(factory, "ALTER TABLE ai_messages DROP CONSTRAINT fk_ai_messages_conversation_user")
    async with factory() as session:
        session.add(AiMessage(conversation_id=mine, user_id=bob, seq=1, role="user", content="x"))
        await session.commit()
    result = await gate(factory, settings_factory(), doctor.check_conversations_private)
    assert result.state is State.FAIL
    assert "1 messages in another user's conversation" in result.detail


async def test_a_run_on_another_users_conversation_fails(
    factory: Factory, settings_factory: Any
) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    mine = await new_conversation(factory, alice)
    await sql(factory, "ALTER TABLE ai_runs DROP CONSTRAINT fk_ai_runs_conversation_user")
    await save(factory, record(bob, conversation_id=mine))
    result = await gate(factory, settings_factory(), doctor.check_conversations_private)
    assert result.state is State.FAIL and "1 runs on another user's conversation" in result.detail


async def test_an_answer_that_cites_another_users_run_fails(
    factory: Factory, settings_factory: Any
) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    theirs = await new_conversation(factory, bob)
    run = record(alice)
    await save(factory, run)
    await sql(factory, "ALTER TABLE ai_messages DROP CONSTRAINT fk_ai_messages_run_user")
    async with factory() as session:
        session.add(
            AiMessage(
                conversation_id=theirs,
                user_id=bob,
                seq=1,
                role="assistant",
                content="a",
                model_run_id=run.run_id,
            )
        )
        await session.commit()
    result = await gate(factory, settings_factory(), doctor.check_conversations_private)
    assert result.state is State.FAIL and "1 answers from another user's run" in result.detail


# ---- the run audit ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"status": RunStatus.FAILED, "error_code": None}, "failed runs with no error code"),
        (
            {"status": RunStatus.COMPLETED, "error_code": "AI_INTERNAL_ERROR"},
            "completed runs that carry an error",
        ),
        ({"status": RunStatus.COMPLETED, "finished_at": None}, "completed runs with no end time"),
        ({"tool_trace": [trace(ok=False, reason=None)]}, "failed tool calls with no reason"),
    ],
    ids=["failed-no-code", "completed-with-error", "completed-no-end", "failed-call-no-reason"],
)
async def test_an_inconsistent_run_fails_the_audit_gate(
    factory: Factory, settings_factory: Any, changes: dict[str, Any], expected: str
) -> None:
    user = await make_user(factory)
    await save(factory, record(user, **changes))
    result = await gate(factory, settings_factory(), doctor.check_run_audit)
    assert result.state is State.FAIL and f"1 {expected}" in result.detail


async def test_an_answer_from_a_run_that_did_not_complete_fails_the_audit_gate(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    run = record(user, conversation_id=conversation, status=RunStatus.FAILED, error_code="X")
    await save(factory, run)
    async with factory() as session:
        await ConversationStore(session).append_exchange(
            user,
            conversation,
            run_id=run.run_id,
            question="q",
            answer="a",
            citations=[],
            now=at(3),
        )
        await session.commit()
    result = await gate(factory, settings_factory(), doctor.check_run_audit)
    assert result.state is State.FAIL
    assert "1 answers that belong to a run that did not complete" in result.detail


async def test_a_failed_run_with_its_error_code_is_consistent(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    await save(factory, record(user, status=RunStatus.FAILED, error_code="AI_ASSISTANT_DEGRADED"))
    assert (await gate(factory, settings_factory(), doctor.check_run_audit)).state is State.PASS


# ---- model pinning ----------------------------------------------------------------------------


async def test_runs_answered_by_the_model_asked_for_pass_and_are_counted(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    await save(
        factory,
        record(user, reported_models=["model-x"]),
        record(user, reported_models=["model-x", "model-x"]),
        record(user),  # the provider never said
    )
    result = await gate(factory, settings_factory(), doctor.check_model_pinning)
    assert result.state is State.PASS
    assert "2 of 3 run(s) report which model answered" in result.detail


async def test_a_run_answered_by_another_model_is_a_warning_not_a_failure(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    await save(
        factory,
        record(user, reported_models=["model-x"]),
        record(user, reported_models=["model-x", "model-x-2026-11"]),
    )
    result = await gate(factory, settings_factory(), doctor.check_model_pinning)
    assert result.state is State.WARN
    assert "1 run(s) answered by a model other than the one asked for" in result.detail


# ---- context and the point in time ------------------------------------------------------------


async def test_a_snapshot_with_no_chart_entry_fails(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    await save(factory, record(user, context_snapshot={"something": "else"}))
    result = await gate(factory, settings_factory(), doctor.check_context_snapshot)
    assert result.state is State.FAIL and "1 snapshots with no chart entry" in result.detail


async def test_a_replay_chart_that_reaches_past_its_moment_fails(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    later = (at(0) + timedelta(hours=1)).isoformat()
    await save(
        factory, record(user, as_of=at(0), context_snapshot={"chart": {"visible_to": later}})
    )
    result = await gate(factory, settings_factory(), doctor.check_context_snapshot)
    assert result.state is State.FAIL
    assert "1 replay runs whose chart reaches past their moment" in result.detail


async def test_a_run_with_no_chart_open_is_a_well_formed_snapshot(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    await save(factory, record(user, as_of=at(0), context_snapshot={"chart": None}))
    assert (
        await gate(factory, settings_factory(), doctor.check_context_snapshot)
    ).state is State.PASS


async def test_evidence_first_seen_after_the_moment_fails(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    late = entry("E1", first_observed_at=at(0) + timedelta(minutes=5))
    await save(factory, record(user, as_of=at(0), evidence=[late]))
    result = await gate(factory, settings_factory(), doctor.check_point_in_time_data)
    assert result.state is State.FAIL
    assert "1 evidence first seen after the moment under study" in result.detail


async def test_evidence_that_does_not_carry_its_runs_constraint_fails(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    run = record(user, as_of=at(10), evidence=[entry("E1", first_observed_at=at(1))])
    await save(factory, run)
    assert (
        await gate(factory, settings_factory(), doctor.check_point_in_time_data)
    ).state is State.PASS
    await sql(factory, "UPDATE ai_evidence SET as_of = NULL")
    result = await gate(factory, settings_factory(), doctor.check_point_in_time_data)
    assert result.state is State.FAIL and "constraint differs from their run's" in result.detail


async def test_a_live_run_may_see_evidence_of_any_age(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    await save(factory, record(user, as_of=None, evidence=[entry("E1", first_observed_at=at(500))]))
    assert (
        await gate(factory, settings_factory(), doctor.check_point_in_time_data)
    ).state is State.PASS


# ---- citations --------------------------------------------------------------------------------


async def test_a_stored_citation_the_run_was_never_shown_fails(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    await exchange(
        factory,
        user,
        conversation,
        minute=1,
        citations=[{"citation_id": "C1", "evidence_id": "E9"}],  # the run's evidence is E1 only
    )
    result = await gate(factory, settings_factory(), doctor.check_citations_stored)
    assert result.state is State.FAIL
    assert "1 stored citations the run was never shown" in result.detail
    assert ":E9" in result.detail


async def test_citations_that_rest_on_the_runs_evidence_pass(
    factory: Factory, settings_factory: Any
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    run_id = uuid.uuid4()
    await exchange(
        factory,
        user,
        conversation,
        minute=1,
        run_id=run_id,
        citations=[{"citation_id": "C1", "evidence_id": "E1"}],
    )
    result = await gate(factory, settings_factory(), doctor.check_citations_stored)
    assert result.state is State.PASS and "1 stored citation(s)" in result.detail
