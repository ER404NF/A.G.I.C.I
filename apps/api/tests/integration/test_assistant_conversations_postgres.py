"""Stored conversations and run audits on real PostgreSQL (M10.43-M10.47, M10.64-M10.66).

What matters most here is privacy (M10.44): every read and write goes through the user's id, a
conversation of someone else is "not found", and the database itself refuses a message or a run
that points at another user's conversation. Then the order of messages, the title, the archive and
what a run's audit keeps.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Factory
from tests.integration.test_marketdata_query_postgres import AAPL, _seed_instruments
from trading_platform.assistant.evidence import EvidenceEntry
from trading_platform.assistant.persistence.models import (
    DEFAULT_TITLE,
    AiConversation,
    AiEvidence,
    AiMessage,
    AiRun,
    AiToolCall,
)
from trading_platform.assistant.persistence.recorder import CompositeRecorder, PersistingRecorder
from trading_platform.assistant.persistence.store import (
    HISTORY_MESSAGES,
    ConversationNotFound,
    ConversationStore,
    InvalidConversation,
)
from trading_platform.assistant.providers.base import Usage
from trading_platform.assistant.runs import RunRecord, RunStatus, ToolTraceEntry
from trading_platform.assistant.verifier import Citation
from trading_platform.core.clock import FrozenClock
from trading_platform.db.models.user import User

T0 = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


async def make_user(factory: Factory) -> uuid.UUID:
    user_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            User(id=user_id, email=f"{user_id}@example.com", password_hash="x", updated_at=T0)
        )
        await session.commit()
    return user_id


async def new_conversation(
    factory: Factory, user_id: uuid.UUID, *, minute: int = 0, **kwargs: Any
) -> uuid.UUID:
    async with factory() as session:
        summary = await ConversationStore(session).create(user_id, now=at(minute), **kwargs)
        await session.commit()
        return summary.conversation_id


async def exchange(
    factory: Factory,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    minute: int,
    question: str = "What is up?",
    answer: str = "Nothing [E1].",
    run_id: uuid.UUID | None = None,
    citations: list[dict[str, Any]] | None = None,
) -> uuid.UUID:
    run = run_id or uuid.uuid4()
    async with factory() as session:
        store = ConversationStore(session)
        await store.save_run(record(user_id, run_id=run, conversation_id=conversation_id))
        await store.append_exchange(
            user_id,
            conversation_id,
            run_id=run,
            question=question,
            answer=answer,
            citations=citations if citations is not None else [{"citation_id": "C1"}],
            now=at(minute),
        )
        await session.commit()
    return run


def entry(evidence_id: str = "E1", call_id: str = "call_1", **over: Any) -> EvidenceEntry:
    fields: dict[str, Any] = {
        "evidence_id": evidence_id,
        "tool": "get_news_events",
        "call_id": call_id,
        "source_type": "news_item",
        "source_object_id": f"news:{evidence_id}",
        "title": "A headline",
        "publisher": "Example Daily",
        "source_url": "https://example.com/a",
        "locator": None,
        "published_at": at(-5),
        "first_observed_at": at(-4),
        "sha256": "a" * 64,
    }
    return EvidenceEntry(**{**fields, **over})


def trace(call_id: str = "call_1", **over: Any) -> ToolTraceEntry:
    fields: dict[str, Any] = {
        "call_id": call_id,
        "tool": "get_news_events",
        "arguments": '{"limit": 5}',
        "ok": True,
        "reason": None,
        "details": (),
        "duration_ms": 12.5,
        "result_bytes": 900,
        "result_sha256": "b" * 64,
        "arguments_sha256": "c" * 64,
        "started_at": at(1) + timedelta(seconds=30),
        "tool_version": "1.0.0",
        "evidence_ids": ("E1",),
    }
    return ToolTraceEntry(**{**fields, **over})


def record(user_id: uuid.UUID, **over: Any) -> RunRecord:
    fields: dict[str, Any] = {
        "run_id": uuid.uuid4(),
        "user_id": user_id,
        "provider": "fake",
        "model": "model-x",
        "prompt_version": "4",
        "registry_version": "1.0.0",
        "registry_fingerprint": "f" * 64,
        "as_of": None,
        "started_at": at(1),
        "finished_at": at(1) + timedelta(milliseconds=2500),
        "status": RunStatus.COMPLETED,
        "tools_offered": ("get_news_events",),
        "rounds": 2,
        "answer": "Nothing [E1].",
        "usage": Usage(100, 40, 140),
        "question": "What is up?",
        "tool_trace": [trace()],
        "evidence": [entry()],
    }
    return RunRecord(**{**fields, **over})


# ---- creating ---------------------------------------------------------------------------------


async def test_a_new_conversation_is_global_untitled_and_empty(factory: Factory) -> None:
    user = await make_user(factory)
    async with factory() as session:
        summary = await ConversationStore(session).create(user, now=at(0))
    assert (summary.title, summary.scope, summary.message_count) == (DEFAULT_TITLE, "GLOBAL", 0)
    assert (summary.instrument_id, summary.as_of) == (None, None)
    assert summary.created_at == summary.updated_at == at(0)


async def test_a_conversation_can_be_bound_to_an_instrument_or_a_replay(factory: Factory) -> None:
    user = await make_user(factory)
    await _seed_instruments(factory)
    async with factory() as session:
        store = ConversationStore(session)
        bound = await store.create(user, now=at(0), scope="INSTRUMENT_BOUND", instrument_id=AAPL)
        replay = await store.create(user, now=at(0), scope="REPLAY_BOUND", as_of=at(-60))
        mixed = await store.create(
            user, now=at(0), scope="REPLAY_BOUND", as_of=at(-60), instrument_id=AAPL
        )
    assert (bound.scope, bound.instrument_id, bound.as_of) == ("INSTRUMENT_BOUND", AAPL, None)
    assert (replay.scope, replay.instrument_id, replay.as_of) == ("REPLAY_BOUND", None, at(-60))
    assert mixed.instrument_id == AAPL and mixed.as_of == at(-60)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"scope": "EVERYTHING"},
        {"scope": "GLOBAL", "instrument_id": AAPL},
        {"scope": "GLOBAL", "as_of": at(0)},
        {"scope": "INSTRUMENT_BOUND"},
        {"scope": "INSTRUMENT_BOUND", "instrument_id": AAPL, "as_of": at(0)},
        {"scope": "REPLAY_BOUND"},
        {"scope": "REPLAY_BOUND", "as_of": datetime(2026, 1, 1)},
        {"title": "   "},
        {"title": "x" * 121},
    ],
)
async def test_a_conversation_that_does_not_fit_its_binding_is_refused(
    factory: Factory, kwargs: dict[str, Any]
) -> None:
    user = await make_user(factory)
    async with factory() as session:
        with pytest.raises(InvalidConversation):
            await ConversationStore(session).create(user, now=at(0), **kwargs)


@pytest.mark.parametrize(
    "values",
    [
        {"scope": "GLOBAL", "as_of": at(0)},
        {"scope": "INSTRUMENT_BOUND"},
        {"scope": "REPLAY_BOUND"},
        {"scope": "OTHER"},
        {"title": " "},
    ],
)
async def test_the_database_enforces_the_binding_too(
    factory: Factory, values: dict[str, Any]
) -> None:
    user = await make_user(factory)
    async with factory() as session:
        session.add(AiConversation(user_id=user, **values))
        with pytest.raises(IntegrityError):
            await session.flush()


async def test_a_title_is_trimmed_and_kept_on_one_line(factory: Factory) -> None:
    user = await make_user(factory)
    async with factory() as session:
        summary = await ConversationStore(session).create(
            user, now=at(0), title="  My   research \n notes  "
        )
    assert summary.title == "My research notes"


# ---- privacy ----------------------------------------------------------------------------------


async def test_a_conversation_is_invisible_to_every_other_user(factory: Factory) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    mine = await new_conversation(factory, alice)
    await exchange(factory, alice, mine, minute=1)
    async with factory() as session:
        store = ConversationStore(session)
        assert [c.conversation_id for c in await store.list_recent(alice)] == [mine]
        assert await store.list_recent(bob) == []
        for call in (
            store.get(bob, mine),
            store.recent_messages(bob, mine),
            store.binding(bob, mine),
            store.rename(bob, mine, "mine now", now=at(9)),
            store.archive(bob, mine, now=at(9)),
            store.append_exchange(
                bob,
                mine,
                run_id=uuid.uuid4(),
                question="q",
                answer="a",
                citations=[],
                now=at(9),
            ),
        ):
            with pytest.raises(ConversationNotFound):
                await call
        await session.rollback()
    async with factory() as session:  # nothing of bob's attempts reached the data
        detail = await ConversationStore(session).get(alice, mine)
        assert detail.summary.title != "mine now" and len(detail.messages) == 2


async def test_an_unknown_conversation_is_not_found(factory: Factory) -> None:
    user = await make_user(factory)
    async with factory() as session:
        with pytest.raises(ConversationNotFound):
            await ConversationStore(session).get(user, uuid.uuid4())


async def test_the_database_refuses_a_message_in_another_users_conversation(
    factory: Factory,
) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    mine = await new_conversation(factory, alice)
    async with factory() as session:
        session.add(
            AiMessage(conversation_id=mine, user_id=bob, seq=1, role="user", content="hello")
        )
        with pytest.raises(IntegrityError):
            await session.flush()


async def test_the_database_refuses_a_run_that_points_at_another_users_conversation(
    factory: Factory,
) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    mine = await new_conversation(factory, alice)
    async with factory() as session:
        with pytest.raises(IntegrityError):
            await ConversationStore(session).save_run(record(bob, conversation_id=mine))


async def test_the_database_refuses_an_answer_that_cites_another_users_run(
    factory: Factory,
) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    theirs = await new_conversation(factory, bob)
    run = uuid.uuid4()
    async with factory() as session:
        await ConversationStore(session).save_run(record(alice, run_id=run))
        await session.commit()
    async with factory() as session:
        session.add(
            AiMessage(
                conversation_id=theirs,
                user_id=bob,
                seq=1,
                role="assistant",
                content="a",
                model_run_id=run,
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()


# ---- listing, reading, renaming, archiving ----------------------------------------------------


async def test_the_list_is_newest_first_with_counts_and_without_archived(factory: Factory) -> None:
    user = await make_user(factory)
    old = await new_conversation(factory, user, minute=0, title="Old")
    busy = await new_conversation(factory, user, minute=1, title="Busy")
    gone = await new_conversation(factory, user, minute=2, title="Gone")
    await exchange(factory, user, old, minute=10)  # touching a conversation brings it to the top
    await exchange(factory, user, busy, minute=5)
    await exchange(factory, user, busy, minute=6)
    async with factory() as session:
        await ConversationStore(session).archive(user, gone, now=at(11))
        await session.commit()
    async with factory() as session:
        rows = await ConversationStore(session).list_recent(user)
    assert [(c.title, c.message_count) for c in rows] == [("Old", 2), ("Busy", 4)]


async def test_the_list_is_fifty_conversations_at_most_unless_asked_for_fewer(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    async with factory() as session:
        store = ConversationStore(session)
        for minute in range(51):
            await store.create(user, now=at(minute), title=f"C{minute}")
        await session.commit()
    async with factory() as session:
        rows = await ConversationStore(session).list_recent(user)
    assert len(rows) == 50
    assert rows[0].title == "C50" and rows[-1].title == "C1"  # the oldest one is the one left out


async def test_the_list_is_limited(factory: Factory) -> None:
    user = await make_user(factory)
    for minute in range(5):
        await new_conversation(factory, user, minute=minute, title=f"C{minute}")
    async with factory() as session:
        rows = await ConversationStore(session).list_recent(user, limit=3)
    assert [c.title for c in rows] == ["C4", "C3", "C2"]


async def test_a_conversation_reads_back_in_order_with_its_citations(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    cited = [{"citation_id": "C1", "title": "10-K"}]
    run = await exchange(
        factory,
        user,
        conversation,
        minute=1,
        question="First?",
        answer="Yes [E1].",
        citations=cited,
    )
    await exchange(factory, user, conversation, minute=2, question="Second?", answer="No.")
    async with factory() as session:
        detail = await ConversationStore(session).get(user, conversation)
    assert [(m.seq, m.role, m.content) for m in detail.messages] == [
        (1, "user", "First?"),
        (2, "assistant", "Yes [E1]."),
        (3, "user", "Second?"),
        (4, "assistant", "No."),
    ]
    assert detail.messages[0].citations is None and detail.messages[0].run_id is None
    assert detail.messages[1].citations == cited and detail.messages[1].run_id == run
    assert detail.summary.message_count == 4


async def test_renaming_keeps_the_messages_and_refuses_a_blank_title(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    await exchange(factory, user, conversation, minute=1)
    async with factory() as session:
        store = ConversationStore(session)
        renamed = await store.rename(user, conversation, " Apple  filing ", now=at(5))
        assert (renamed.title, renamed.message_count, renamed.updated_at) == (
            "Apple filing",
            2,
            at(5),
        )
        with pytest.raises(InvalidConversation):
            await store.rename(user, conversation, "  ", now=at(6))
        with pytest.raises(InvalidConversation):
            await store.rename(user, conversation, "x" * 121, now=at(6))


async def test_an_archived_conversation_is_gone_to_the_user_but_not_destroyed(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    await exchange(factory, user, conversation, minute=1)
    async with factory() as session:
        await ConversationStore(session).archive(user, conversation, now=at(5))
        await session.commit()
    async with factory() as session:
        store = ConversationStore(session)
        assert await store.list_recent(user) == []
        for call in (
            store.get(user, conversation),
            store.recent_messages(user, conversation),
            store.rename(user, conversation, "back", now=at(6)),
            store.archive(user, conversation, now=at(6)),
            store.append_exchange(
                user,
                conversation,
                run_id=uuid.uuid4(),
                question="q",
                answer="a",
                citations=[],
                now=at(6),
            ),
        ):
            with pytest.raises(ConversationNotFound):
                await call
        await session.rollback()
    async with factory() as session:  # the rows are still there
        row = await session.get(AiConversation, conversation)
        assert row is not None and row.archived_at == at(5)
        count = await session.scalar(select(text("count(*)")).select_from(AiMessage))
        assert count == 2


# ---- appending exchanges ----------------------------------------------------------------------


async def test_the_first_question_names_an_untitled_conversation_once(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    await exchange(factory, user, conversation, minute=1, question="  Explain\n  the   chart  ")
    await exchange(factory, user, conversation, minute=2, question="Something else entirely")
    async with factory() as session:
        detail = await ConversationStore(session).get(user, conversation)
    assert detail.summary.title == "Explain the chart"
    assert detail.summary.updated_at == at(2)


async def test_a_title_the_user_chose_is_not_replaced(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user, title="Mine")
    await exchange(factory, user, conversation, minute=1, question="Something")
    async with factory() as session:
        assert (await ConversationStore(session).get(user, conversation)).summary.title == "Mine"


async def test_a_long_first_question_gives_a_short_title(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    await exchange(factory, user, conversation, minute=1, question="word " * 40)
    async with factory() as session:
        title = (await ConversationStore(session).get(user, conversation)).summary.title
    assert len(title) == 60 and title.endswith("…")


async def test_a_title_made_of_one_long_word_is_cut_at_exactly_sixty_characters(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    await exchange(factory, user, conversation, minute=1, question="y" * 100)
    async with factory() as session:
        title = (await ConversationStore(session).get(user, conversation)).summary.title
    assert title == "y" * 59 + "\u2026"
    sixty = await new_conversation(factory, user)
    await exchange(factory, user, sixty, minute=2, question="z" * 60)
    async with factory() as session:
        assert (await ConversationStore(session).get(user, sixty)).summary.title == "z" * 60


async def test_appending_does_not_wait_for_a_run_that_is_being_written_beside_it(
    factory: Factory,
) -> None:
    # a run insert holds a key-share lock on its conversation row through the foreign key; the lock
    # taken to append messages must not wait for it (FOR UPDATE would, and could deadlock)
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    first = uuid.uuid4()
    async with factory() as session:
        await ConversationStore(session).save_run(
            record(user, run_id=first, conversation_id=conversation)
        )
        await session.commit()
    async with factory() as writing, factory() as appending:
        await ConversationStore(writing).save_run(record(user, conversation_id=conversation))
        # ``writing`` has not committed: its insert still holds the key-share lock
        await appending.execute(text("SET LOCAL lock_timeout = '1500ms'"))
        await ConversationStore(appending).append_exchange(
            user,
            conversation,
            run_id=first,
            question="q",
            answer="a",
            citations=[],
            now=at(3),
        )
        await appending.commit()
        await writing.rollback()
    async with factory() as session:
        detail = await ConversationStore(session).get(user, conversation)
    assert [m.content for m in detail.messages] == ["q", "a"]


async def test_two_turns_at_once_take_different_places(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)

    async def turn(minute: int) -> None:
        await exchange(factory, user, conversation, minute=minute, question=f"q{minute}")

    await asyncio.gather(turn(1), turn(2), turn(3))
    async with factory() as session:
        detail = await ConversationStore(session).get(user, conversation)
    assert [m.seq for m in detail.messages] == list(range(1, 7))
    assert [m.role for m in detail.messages] == ["user", "assistant"] * 3


async def test_the_recorders_of_turns_that_finish_together_do_not_collide(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    runs = [
        record(user, conversation_id=conversation, question=f"q{n}", answer=f"a{n}")
        for n in range(4)
    ]
    await asyncio.gather(*(recorder(factory).save(run) for run in runs))
    async with factory() as session:
        detail = await ConversationStore(session).get(user, conversation)
    assert [m.seq for m in detail.messages] == list(range(1, 9))
    pairs = [(detail.messages[i].content, detail.messages[i + 1].content) for i in range(0, 8, 2)]
    assert sorted(pairs) == [
        (f"q{n}", f"a{n}") for n in range(4)
    ]  # each question beside its answer


async def test_an_answer_may_only_carry_citations_if_it_is_an_answer(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    async with factory() as session:
        session.add(
            AiMessage(
                conversation_id=conversation,
                user_id=user,
                seq=1,
                role="user",
                content="q",
                citations=[{"citation_id": "C1"}],
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()


async def test_a_message_has_text_and_a_known_role(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    for values in ({"role": "system", "content": "x"}, {"role": "user", "content": "  "}):
        async with factory() as session:
            session.add(AiMessage(conversation_id=conversation, user_id=user, seq=1, **values))
            with pytest.raises(IntegrityError):
                await session.flush()


async def test_recent_messages_are_the_last_ones_oldest_first(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    for n in range(1, 6):
        await exchange(factory, user, conversation, minute=n, question=f"q{n}", answer=f"a{n}")
    async with factory() as session:
        store = ConversationStore(session)
        last = await store.recent_messages(user, conversation, limit=3)
        everything = await store.recent_messages(user, conversation)
    assert [m.content for m in last] == ["a4", "q5", "a5"]
    assert HISTORY_MESSAGES == 12 and len(everything) == 10


async def test_the_binding_names_the_scope_without_the_messages(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user, scope="REPLAY_BOUND", as_of=at(-30))
    async with factory() as session:
        binding = await ConversationStore(session).binding(user, conversation)
    assert (binding.scope, binding.as_of) == ("REPLAY_BOUND", at(-30))


# ---- the audit of a run -----------------------------------------------------------------------


async def test_a_run_keeps_what_ran_how_and_with_what_result(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    snapshot = {"chart": {"symbol": "AAPL"}}
    run = record(
        user,
        conversation_id=conversation,
        as_of=at(-10),
        context_snapshot=snapshot,
        regenerations=1,
        history_dropped=2,
        results_omitted=3,
        insufficient_evidence=True,
    )
    async with factory() as session:
        await ConversationStore(session).save_run(run)
        await session.commit()
    async with factory() as session:
        row = await session.get(AiRun, run.run_id)
        assert row is not None
        assert (row.user_id, row.conversation_id, row.provider, row.model) == (
            user,
            conversation,
            "fake",
            "model-x",
        )
        assert (row.prompt_version, row.tool_registry_version) == ("4", "1.0.0")
        assert row.tool_registry_fingerprint == "f" * 64 and row.retrieval_version is None
        assert (row.started_at, row.completed_at, row.latency_ms) == (at(1), run.finished_at, 2500)
        assert (row.status, row.error_code, row.rounds) == ("COMPLETED", None, 2)
        assert (row.input_token_count, row.output_token_count) == (100, 40)
        assert row.tools_offered == ["get_news_events"] and row.context_snapshot == snapshot
        assert row.as_of == at(-10)
        assert (row.regenerations, row.history_dropped, row.results_omitted) == (1, 2, 3)
        assert row.insufficient_evidence is True


async def test_the_models_the_provider_reported_are_kept_with_the_run(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    run = record(user, reported_models=["served/a", "served/b"])
    await save_run_only(factory, run)
    async with factory() as session:
        row = await session.get(AiRun, run.run_id)
    assert row is not None and row.reported_models == ["served/a", "served/b"]


async def test_a_run_whose_provider_named_no_model_keeps_an_empty_list(factory: Factory) -> None:
    user = await make_user(factory)
    run = record(user)
    await save_run_only(factory, run)
    async with factory() as session:
        row = await session.get(AiRun, run.run_id)
    assert row is not None and row.reported_models == []


async def test_a_run_without_usage_or_end_time_has_no_numbers_for_them(factory: Factory) -> None:
    user = await make_user(factory)
    run = record(user, usage=None, finished_at=None, status=RunStatus.CANCELLED)
    async with factory() as session:
        await ConversationStore(session).save_run(run)
        await session.commit()
    async with factory() as session:
        row = await session.get(AiRun, run.run_id)
    assert row is not None and row.status == "CANCELLED"
    assert (row.input_token_count, row.output_token_count, row.latency_ms) == (None, None, None)
    assert row.completed_at is None and row.conversation_id is None


async def test_a_run_with_no_snapshot_has_no_value_rather_than_a_json_null(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    run = record(user)  # no chart was open
    await save_run_only(factory, run)
    async with factory() as session:
        row = (
            await session.execute(
                text("SELECT context_snapshot IS NULL, jsonb_typeof(context_snapshot) FROM ai_runs")
            )
        ).one()
    assert row[0] is True and row[1] is None


async def save_run_only(factory: Factory, run: Any) -> None:
    async with factory() as session:
        await ConversationStore(session).save_run(run)
        await session.commit()


async def test_each_tool_call_keeps_a_hash_not_the_arguments(factory: Factory) -> None:
    user = await make_user(factory)
    run = record(
        user,
        tool_trace=[
            trace("call_1"),
            trace(
                "call_2",
                tool="get_chart_snapshot",
                ok=False,
                reason="UNKNOWN_TOOL",
                details=("no such tool",),
                result_sha256=None,
                evidence_ids=(),
                started_at=None,
                tool_version=None,
            ),
        ],
    )
    async with factory() as session:
        await ConversationStore(session).save_run(run)
        await session.commit()
    async with factory() as session:
        rows = (await session.execute(select(AiToolCall).order_by(AiToolCall.seq))).scalars().all()
    first, second = rows
    assert (first.seq, first.provider_call_id, first.tool_name, first.tool_version) == (
        1,
        "call_1",
        "get_news_events",
        "1.0.0",
    )
    assert first.arguments_hash == "c" * 64 and first.result_hash == "b" * 64
    assert (first.ok, first.duration_ms, first.result_bytes) == (True, 12.5, 900)
    assert first.evidence_ids == ["E1"] and first.started_at == at(1) + timedelta(seconds=30)
    assert (second.seq, second.ok, second.reason, second.details) == (
        2,
        False,
        "UNKNOWN_TOOL",
        ["no such tool"],
    )
    assert second.result_hash is None and second.evidence_ids == []
    assert second.started_at == at(1)  # the run's start when the call's own is unknown
    assert "limit" not in repr(rows)  # the arguments themselves are nowhere in the audit


async def test_the_evidence_of_a_run_is_kept_in_order_with_hashes_and_the_constraint(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    run = record(
        user,
        as_of=at(-10),
        evidence=[entry("E1"), entry("E2", call_id="call_2", sha256="d" * 64, title=None)],
    )
    async with factory() as session:
        await ConversationStore(session).save_run(run)
        await session.commit()
    async with factory() as session:
        rows = (
            (await session.execute(select(AiEvidence).order_by(AiEvidence.position)))
            .scalars()
            .all()
        )
    assert [(r.position, r.evidence_id, r.provider_call_id) for r in rows] == [
        (1, "E1", "call_1"),
        (2, "E2", "call_2"),
    ]
    first = rows[0]
    assert (first.tool_name, first.source_type, first.source_object_id) == (
        "get_news_events",
        "news_item",
        "news:E1",
    )
    assert (first.title, first.publisher, first.source_url) == (
        "A headline",
        "Example Daily",
        "https://example.com/a",
    )
    assert (first.published_at, first.first_observed_at) == (at(-5), at(-4))
    assert first.sha256 == "a" * 64 and rows[1].sha256 == "d" * 64 and rows[1].title is None
    assert all(r.as_of == at(-10) for r in rows)  # the point-in-time constraint travels with it


async def test_an_unknown_status_is_stored_as_a_failure_not_dropped(factory: Factory) -> None:
    user = await make_user(factory)
    run = record(user, status=None)
    async with factory() as session:
        await ConversationStore(session).save_run(run)
        await session.commit()
        row = await session.get(AiRun, run.run_id)
        assert row is not None and row.status == "FAILED"


# ---- the recorders ----------------------------------------------------------------------------


def recorder(factory: Factory) -> PersistingRecorder:
    return PersistingRecorder(factory, FrozenClock(at(30)))


async def stored(factory: Factory, user: uuid.UUID, conversation: uuid.UUID) -> list[str]:
    async with factory() as session:
        detail = await ConversationStore(session).get(user, conversation)
    return [m.content for m in detail.messages]


async def test_a_delivered_answer_joins_its_conversation_with_the_run_audit(
    factory: Factory,
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    cite = Citation(
        "C1", "E1", "news_item", "news:E1", "https://example.com/a", None, "H", "P", None, None
    )
    run = record(user, conversation_id=conversation, question="Why?", citations=(cite,))
    await recorder(factory).save(run)
    assert await stored(factory, user, conversation) == ["Why?", "Nothing [E1]."]
    async with factory() as session:
        detail = await ConversationStore(session).get(user, conversation)
        assert detail.messages[1].run_id == run.run_id
        assert detail.messages[1].citations is not None
        assert detail.messages[1].citations[0]["citation_id"] == "C1"
        assert detail.messages[1].created_at == run.finished_at
        assert await session.get(AiRun, run.run_id) is not None
        assert detail.summary.title == "Why?"


@pytest.mark.parametrize(
    "status", [RunStatus.FAILED, RunStatus.CANCELLED], ids=["failed", "cancelled"]
)
async def test_a_turn_that_did_not_finish_leaves_the_audit_but_no_messages(
    factory: Factory, status: RunStatus
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    run = record(user, conversation_id=conversation, status=status, answer="Some text so far")
    await recorder(factory).save(run)
    assert await stored(factory, user, conversation) == []
    async with factory() as session:
        row = await session.get(AiRun, run.run_id)
        assert row is not None and row.status == status.value


async def test_a_run_outside_any_conversation_is_only_audited(
    factory: Factory, caplog: pytest.LogCaptureFixture
) -> None:
    user = await make_user(factory)
    run = record(user)
    with caplog.at_level(logging.WARNING, logger="trading_platform.assistant"):
        await recorder(factory).save(run)
    assert "no longer there" not in caplog.text  # it never tried to join a conversation
    async with factory() as session:
        assert await session.get(AiRun, run.run_id) is not None
        assert await session.scalar(select(text("count(*)")).select_from(AiMessage)) == 0


async def test_a_blank_answer_is_not_stored_as_a_message(factory: Factory) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    await recorder(factory).save(record(user, conversation_id=conversation, answer="   "))
    assert await stored(factory, user, conversation) == []


async def test_a_conversation_archived_during_the_turn_keeps_the_audit_only(
    factory: Factory, caplog: pytest.LogCaptureFixture
) -> None:
    user = await make_user(factory)
    conversation = await new_conversation(factory, user)
    async with factory() as session:
        await ConversationStore(session).archive(user, conversation, now=at(2))
        await session.commit()
    run = record(user, conversation_id=conversation)
    with caplog.at_level(logging.WARNING, logger="trading_platform.assistant"):
        await recorder(factory).save(run)
    async with factory() as session:
        assert await session.get(AiRun, run.run_id) is not None
        assert await session.scalar(select(text("count(*)")).select_from(AiMessage)) == 0
    assert str(run.run_id) in caplog.text and "no longer there" in caplog.text
    assert "Nothing" not in caplog.text  # the answer is not logged


async def test_a_run_for_someone_elses_conversation_is_refused_by_the_database(
    factory: Factory,
) -> None:
    alice, bob = await make_user(factory), await make_user(factory)
    mine = await new_conversation(factory, alice)
    with pytest.raises(IntegrityError):
        await recorder(factory).save(record(bob, conversation_id=mine))
    assert await stored(factory, alice, mine) == []


class Collect:
    def __init__(self, fail: Exception | None = None) -> None:
        self.seen: list[RunRecord] = []
        self.fail = fail

    async def save(self, record: RunRecord) -> None:
        self.seen.append(record)
        if self.fail is not None:
            raise self.fail


async def test_every_recorder_runs_even_when_an_earlier_one_fails() -> None:
    first, second, third = Collect(RuntimeError("first")), Collect(), Collect(ValueError("third"))
    run = record(uuid.uuid4())
    with pytest.raises(RuntimeError, match="first"):
        await CompositeRecorder(first, second, third).save(run)
    assert first.seen == second.seen == third.seen == [run]


async def test_a_composite_of_healthy_recorders_is_silent() -> None:
    parts = [Collect(), Collect()]
    run = record(uuid.uuid4())
    await CompositeRecorder(*parts).save(run)
    assert [p.seen for p in parts] == [[run], [run]]
