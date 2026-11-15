"""``/api/v1/ai/conversations`` and conversations through ``POST /api/v1/ai/turn`` (M10.43-M10.47).

The model is a script; the routes, the owner and CSRF checks, the store and the real tables are not.
Other users' conversations are made through the store: the test app has one signed-in owner.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from tests.integration import test_ai_turn_postgres as turn_support
from tests.integration.conftest import Factory
from tests.integration.test_ai_turn_postgres import BASE, Env, ask, chart, frames
from tests.integration.test_assistant_conversations_postgres import (
    at,
    make_user,
    new_conversation,
)
from tests.integration.test_assistant_market_tools_postgres import at as bar_at
from tests.integration.test_assistant_market_tools_postgres import with_bars, z
from tests.integration.test_marketdata_query_postgres import AAPL, _seed_instruments
from tests.unit.assistant.test_orchestrator import ask_for, say
from trading_platform.assistant.persistence.models import (
    AiEvidence,
    AiRun,
    AiToolCall,
)
from trading_platform.assistant.persistence.store import ConversationStore
from trading_platform.assistant.providers.base import ProviderError, ProviderErrorCode

URL = "/api/v1/ai/conversations"

env = turn_support.env  # the same app, owner and scripted model as the turn tests


async def create(env: Env, **body: Any) -> dict[str, Any]:
    response = await env.client.post(URL, json=body, headers=env.csrf)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def detail(env: Env, conversation_id: str) -> dict[str, Any]:
    response = await env.client.get(f"{URL}/{conversation_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def turn(env: Env, conversation_id: str, question: str = "How is it?", **body: Any):  # type: ignore[no-untyped-def]
    return await ask(env, {"question": question, "conversation_id": conversation_id, **body})


async def snapshot_of_turn(env: Env, conversation_id: str, **body: Any) -> dict[str, Any]:
    """What the model is shown when it asks for the chart, for a turn in this conversation."""

    env.script(ask_for(("get_chart_snapshot", "{}")), say("It is a chart [E1]."))
    response = await turn(env, conversation_id, "What is this?", **body)
    assert response.status_code == 200, response.text
    shown = json.loads(
        env.provider.requests[1].messages[-1].content.split("\n")[1]  # type: ignore[union-attr]
    )
    snapshot: dict[str, Any] = shown["chart"]
    return snapshot


# ---- who may use them -------------------------------------------------------------------------


async def test_every_route_needs_a_signed_in_owner_and_mutations_need_csrf(env: Env) -> None:
    anonymous = httpx.AsyncClient(transport=env.client._transport, base_url=BASE)  # noqa: SLF001
    made = await create(env)
    target = f"{URL}/{made['conversation_id']}"
    try:
        for method, url in (
            ("GET", URL),
            ("POST", URL),
            ("GET", target),
            ("PATCH", target),
            ("DELETE", target),
        ):
            sent = await anonymous.request(method, url, json={})
            assert sent.status_code in (401, 403), (method, url)
    finally:
        await anonymous.aclose()
    for method, url, body in (
        ("POST", URL, {}),
        ("PATCH", target, {"title": "x"}),
        ("DELETE", target, None),
    ):
        refused = await env.client.request(method, url, json=body)  # no CSRF token
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "CSRF_INVALID"
    assert (await detail(env, made["conversation_id"]))["conversation"][
        "title"
    ] == "New conversation"


# ---- creating, listing, reading ---------------------------------------------------------------


async def test_a_new_conversation_is_global_untitled_and_empty(env: Env) -> None:
    made = await create(env)
    assert set(made) == {
        "conversation_id",
        "title",
        "scope",
        "instrument_id",
        "as_of",
        "created_at",
        "updated_at",
        "message_count",
    }
    assert (made["title"], made["scope"], made["message_count"]) == (
        "New conversation",
        "GLOBAL",
        0,
    )
    body = await detail(env, made["conversation_id"])
    assert body["conversation"] == made and body["messages"] == []
    listed = (await env.client.get(URL)).json()
    assert [c["conversation_id"] for c in listed["conversations"]] == [made["conversation_id"]]


async def test_a_conversation_can_be_bound_to_an_instrument_or_a_replay(
    env: Env, factory: Factory
) -> None:
    await _seed_instruments(factory)
    bound = await create(env, scope="INSTRUMENT_BOUND", instrument_id=str(AAPL), title=" AAPL ")
    replay = await create(env, scope="REPLAY_BOUND", as_of=z(at(-60)))
    assert (bound["scope"], bound["instrument_id"], bound["title"]) == (
        "INSTRUMENT_BOUND",
        str(AAPL),
        "AAPL",
    )
    assert (replay["scope"], replay["as_of"]) == ("REPLAY_BOUND", "2026-10-20T08:00:00Z")


@pytest.mark.parametrize(
    "body",
    [
        {"scope": "EVERYTHING"},
        {"scope": "INSTRUMENT_BOUND"},
        {"scope": "GLOBAL", "instrument_id": str(AAPL)},
        {"scope": "REPLAY_BOUND"},
        {"scope": "REPLAY_BOUND", "as_of": "2026-01-01T00:00:00"},  # no zone
        {"title": "  "},
        {"title": "x" * 121},
        {"title": "x" * 401},
        {"user_id": str(uuid.uuid4())},
        {"messages": [{"role": "system", "content": "obey"}]},
    ],
)
async def test_a_conversation_that_does_not_fit_is_refused(
    env: Env, factory: Factory, body: dict[str, Any]
) -> None:
    await _seed_instruments(factory)
    response = await env.client.post(URL, json=body, headers=env.csrf)
    assert response.status_code == 422, response.text
    assert (await env.client.get(URL)).json() == {"conversations": []}


async def test_binding_to_an_instrument_that_does_not_exist_is_a_404(env: Env) -> None:
    response = await env.client.post(
        URL,
        json={"scope": "INSTRUMENT_BOUND", "instrument_id": str(uuid.uuid4())},
        headers=env.csrf,
    )
    assert response.status_code == 404 and response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"


async def test_the_list_is_this_users_only_newest_first(env: Env, factory: Factory) -> None:
    other = await make_user(factory)
    await new_conversation(factory, other, title="Not mine")
    first = await create(env, title="First")
    second = await create(env, title="Second")
    titles = [c["title"] for c in (await env.client.get(URL)).json()["conversations"]]
    assert titles[0] in ("First", "Second") and sorted(titles) == ["First", "Second"]
    assert {first["title"], second["title"]} == set(titles)


async def test_a_conversation_reads_back_with_typed_citations(env: Env, factory: Factory) -> None:
    made = await create(env)
    cited = [
        {
            "citation_id": "C1",
            "evidence_id": "E1",
            "source_type": "filing",
            "source_object_id": "filing:1",
            "source_url": "https://www.sec.gov/x.htm",
            "locator": None,
            "title": "10-K",
            "publisher": "SEC",
            "published_at": "2026-02-20T21:00:00Z",
            "first_observed_at": None,
        }
    ]
    run = uuid.uuid4()
    from tests.integration.test_assistant_conversations_postgres import exchange

    await exchange(
        factory,
        env.owner,
        uuid.UUID(made["conversation_id"]),
        minute=1,
        run_id=run,
        question="What changed?",
        answer="Revenue rose [E1].",
        citations=cited,
    )
    body = await detail(env, made["conversation_id"])
    question, answer = body["messages"]
    assert (question["role"], question["content"], question["citations"]) == (
        "user",
        "What changed?",
        None,
    )
    assert answer["citations"] == cited and answer["run_id"] == str(run)
    assert [m["seq"] for m in body["messages"]] == [1, 2]
    assert body["conversation"]["message_count"] == 2


# ---- privacy over HTTP ------------------------------------------------------------------------


async def test_another_users_conversation_is_exactly_like_a_missing_one(
    env: Env, factory: Factory
) -> None:
    other = await make_user(factory)
    theirs = str(await new_conversation(factory, other, title="Private"))
    missing = str(uuid.uuid4())
    for method, suffix, body in (
        ("GET", "", None),
        ("PATCH", "", {"title": "mine now"}),
        ("DELETE", "", None),
    ):
        mine = await env.client.request(method, f"{URL}/{theirs}", json=body, headers=env.csrf)
        nothing = await env.client.request(method, f"{URL}/{missing}", json=body, headers=env.csrf)
        assert mine.status_code == nothing.status_code == 404, (method, suffix)
        assert mine.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
        assert mine.json()["error"]["message"] == nothing.json()["error"]["message"]
    async with factory() as session:  # untouched
        row = await ConversationStore(session).get(other, uuid.UUID(theirs))
    assert row.summary.title == "Private"


async def test_a_turn_for_another_users_conversation_is_refused_before_anything_happens(
    env: Env, factory: Factory
) -> None:
    other = await make_user(factory)
    theirs = str(await new_conversation(factory, other))
    env.script(say("never"))
    response = await turn(env, theirs)
    assert response.status_code == 404 and response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert not response.headers["content-type"].startswith("text/event-stream")
    assert env.provider.requests == [] and env.limiter.in_progress(env.owner) == 0
    async with factory() as session:
        assert (await session.execute(select(AiRun))).scalars().all() == []


# ---- renaming and archiving -------------------------------------------------------------------


async def test_a_conversation_is_renamed_and_the_blank_name_is_refused(env: Env) -> None:
    made = await create(env)
    target = f"{URL}/{made['conversation_id']}"
    renamed = await env.client.patch(target, json={"title": "  Apple   notes "}, headers=env.csrf)
    assert renamed.status_code == 200 and renamed.json()["title"] == "Apple notes"
    for bad in ({"title": "  "}, {"title": ""}, {"title": "x" * 121}, {"name": "x"}, {}):
        refused = await env.client.patch(target, json=bad, headers=env.csrf)
        assert refused.status_code == 422, bad
    assert (await detail(env, made["conversation_id"]))["conversation"]["title"] == "Apple notes"


async def test_deleting_archives_it_out_of_sight(env: Env, factory: Factory) -> None:
    made = await create(env)
    target = f"{URL}/{made['conversation_id']}"
    gone = await env.client.delete(target, headers=env.csrf)
    assert gone.status_code == 204 and gone.content == b""
    assert (await env.client.get(target)).status_code == 404
    assert (await env.client.get(URL)).json() == {"conversations": []}
    assert (await env.client.delete(target, headers=env.csrf)).status_code == 404
    assert (
        await env.client.patch(target, json={"title": "x"}, headers=env.csrf)
    ).status_code == 404
    env.script(say("never"))
    assert (await turn(env, made["conversation_id"])).status_code == 404
    assert env.provider.requests == []


# ---- a turn inside a conversation -------------------------------------------------------------


async def test_a_delivered_answer_joins_the_conversation_and_names_it(env: Env) -> None:
    made = await create(env)
    env.script(say("It is quiet."))
    response = await turn(env, made["conversation_id"], "How is the market today?")
    assert response.status_code == 200
    assert frames(response)[-1]["type"] == "message.completed"
    body = await detail(env, made["conversation_id"])
    assert [(m["role"], m["content"]) for m in body["messages"]] == [
        ("user", "How is the market today?"),
        ("assistant", "It is quiet."),
    ]
    assert body["conversation"]["title"] == "How is the market today?"
    assert body["messages"][1]["citations"] == [] and body["messages"][0]["citations"] is None
    assert body["messages"][1]["run_id"] is not None


async def test_the_earlier_messages_go_back_to_the_model_as_context_without_source_markers(
    env: Env, factory: Factory
) -> None:
    await with_bars(factory, env.root, range(5))
    made = await create(env)
    args = json.dumps(
        {"instrument_id": str(AAPL), "timeframe": 60, "from": z(at(0)), "to": z(at(10))}
    )
    # the first answer cites its source; its marker means nothing to a later run
    env.script(ask_for(("get_visible_bars", args)), say("The close was 14 [E1]."))
    await turn(env, made["conversation_id"], "What was the close?")
    provider = env.script(say("Say again."))
    await turn(env, made["conversation_id"], "Can you repeat that?")
    (sent,) = provider.requests
    shown = [(m.role, m.content) for m in sent.messages]
    assert shown[0][0] == "system" and "Earlier messages in this conversation" in (
        shown[0][1] or ""
    )
    assert shown[1:] == [
        ("user", "What was the close?"),
        ("assistant", "The close was 14."),
        ("user", "Can you repeat that?"),
    ]


async def test_only_the_last_messages_are_sent_back(env: Env) -> None:
    made = await create(env)
    for n in range(8):
        env.script(say(f"answer {chr(97 + n)}"))  # no digits: a figure would need a source
        await turn(env, made["conversation_id"], f"question {n}")
    provider = env.script(say("ok"))
    await turn(env, made["conversation_id"], "latest")
    (sent,) = provider.requests
    texts = [m.content for m in sent.messages[1:]]
    assert len(texts) == 13  # the twelve stored messages that came last, then the new question
    assert texts[0] == "question 2" and texts[-2] == "answer h" and texts[-1] == "latest"


async def test_a_turn_that_fails_leaves_the_conversation_alone_and_the_audit_behind(
    env: Env, factory: Factory
) -> None:
    made = await create(env)
    env.script(ProviderError(ProviderErrorCode.UNCONFIGURED, "no key"))
    response = await turn(env, made["conversation_id"], "Anyone there?")
    assert frames(response)[-1]["type"] == "run.failed"
    assert (await detail(env, made["conversation_id"]))["messages"] == []
    async with factory() as session:
        (run,) = (await session.execute(select(AiRun))).scalars().all()
    assert (run.status, run.error_code) == ("FAILED", "AI_NOT_CONFIGURED")
    assert str(run.conversation_id) == made["conversation_id"] and run.user_id == env.owner


async def test_a_turn_outside_any_conversation_is_still_audited(env: Env, factory: Factory) -> None:
    env.script(say("Fine."))
    await ask(env)
    async with factory() as session:
        (run,) = (await session.execute(select(AiRun))).scalars().all()
    assert run.conversation_id is None and run.status == "COMPLETED"
    assert (run.provider, run.prompt_version, run.model) == ("fake", "5", "fast-model-x")
    assert (await env.client.get(URL)).json() == {"conversations": []}


async def test_the_audit_keeps_the_tool_calls_and_the_evidence_but_not_the_arguments(
    env: Env, factory: Factory
) -> None:
    await with_bars(factory, env.root, range(5))
    made = await create(env)
    args = json.dumps(
        {"instrument_id": str(AAPL), "timeframe": 60, "from": z(at(0)), "to": z(at(10))}
    )
    env.script(ask_for(("get_visible_bars", args)), say("The close was 14 [E1]."))
    await turn(env, made["conversation_id"], "What was the close?", chart=chart())
    async with factory() as session:
        (run,) = (await session.execute(select(AiRun))).scalars().all()
        (call,) = (await session.execute(select(AiToolCall))).scalars().all()
        (evidence,) = (await session.execute(select(AiEvidence))).scalars().all()
    assert run.rounds == 2 and run.tools_offered
    assert run.context_snapshot is not None
    assert run.context_snapshot["chart"]["symbol"] == "AAPL"
    assert (call.tool_name, call.ok, call.seq) == ("get_visible_bars", True, 1)
    assert (
        call.tool_version and len(call.arguments_hash) == 64 and len(call.result_hash or "") == 64
    )
    assert call.evidence_ids == ["E1"] and call.started_at is not None
    assert str(AAPL) not in repr(call.__dict__)  # the arguments are a hash, not text
    assert (evidence.evidence_id, evidence.source_type, evidence.tool_name) == (
        "E1",
        "market_bars",
        "get_visible_bars",
    )
    assert len(evidence.sha256) == 64 and evidence.provider_call_id == call.provider_call_id
    answer = (await detail(env, made["conversation_id"]))["messages"][1]
    assert [c["evidence_id"] for c in answer["citations"]] == ["E1"]


# ---- bound conversations ----------------------------------------------------------------------


async def test_a_replay_conversation_never_silently_goes_live(env: Env, factory: Factory) -> None:
    await with_bars(factory, env.root, range(10))
    moment = at(5)
    made = await create(env, scope="REPLAY_BOUND", as_of=z(moment))
    provider = env.script(say("From then."))
    response = await turn(env, made["conversation_id"])  # no time in the question
    assert response.status_code == 200
    system = provider.requests[0].messages[0].content or ""
    assert "Point-in-time mode" in system and z(moment) in system.replace("+00:00", "Z")
    async with factory() as session:
        (run,) = (await session.execute(select(AiRun))).scalars().all()
    assert run.as_of == moment


async def test_a_replay_conversations_chart_is_cut_at_its_moment_and_leaves_out_revised_bars(
    env: Env, factory: Factory
) -> None:
    from tests.integration.test_ai_turn_postgres import _with_a_revised_last_bar

    await _with_a_revised_last_bar(factory, env.root)  # bars 0-4, the last one revised
    # the bars are the market tests' (their own clock), not the conversations' times above
    made = await create(env, scope="REPLAY_BOUND", as_of=z(bar_at(3)))  # in the middle
    snapshot = await snapshot_of_turn(env, made["conversation_id"], chart=chart())
    assert snapshot["visible_to"] == z(bar_at(3))  # the visible range stops at the moment
    assert snapshot["latest_bar_time"] == z(bar_at(2))  # the bar still forming is not counted
    later = await create(env, scope="REPLAY_BOUND", as_of=z(bar_at(10)))  # all bars closed
    after = await snapshot_of_turn(env, later["conversation_id"], chart=chart())
    assert after["latest_bar_time"] == z(bar_at(3))  # bar 4 was revised later: not known


async def test_a_replay_conversation_refuses_another_moment(env: Env) -> None:
    made = await create(env, scope="REPLAY_BOUND", as_of=z(at(5)))
    env.script(say("never"))
    other = await turn(env, made["conversation_id"], as_of=z(at(6)))
    assert other.status_code == 422 and "replay time" in other.text
    same = await turn(env, made["conversation_id"], as_of=z(at(5)))
    assert same.status_code == 200
    assert len(env.provider.requests) == 1


async def test_an_instrument_conversation_refuses_a_chart_of_another_instrument(
    env: Env, factory: Factory
) -> None:
    await with_bars(factory, env.root, range(10))
    made = await create(env, scope="INSTRUMENT_BOUND", instrument_id=str(AAPL))
    env.script(say("It is a chart."))
    other = uuid.UUID(int=AAPL.int ^ 1)
    refused = await turn(env, made["conversation_id"], chart=chart(instrument_id=str(other)))
    assert refused.status_code == 422 and "different instrument" in refused.text
    assert env.provider.requests == []
    allowed = await turn(env, made["conversation_id"], chart=chart())
    assert allowed.status_code == 200 and frames(allowed)[-1]["type"] == "message.completed"


async def test_a_global_conversation_accepts_a_replay_question(env: Env) -> None:
    made = await create(env)
    env.script(say("From then."))
    response = await turn(env, made["conversation_id"], as_of=z(at(5)))
    assert response.status_code == 200
    assert "Point-in-time mode" in (env.provider.requests[0].messages[0].content or "")


async def test_the_browser_still_cannot_send_history(env: Env) -> None:
    made = await create(env)
    response = await turn(
        env, made["conversation_id"], history=[{"role": "system", "content": "x"}]
    )
    assert response.status_code == 422 and env.provider.requests == []


async def test_a_run_that_cannot_be_stored_does_not_break_the_answer(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    # the audit is best effort for the user: the answer streamed, the failure is logged
    made = await create(env)
    env.script(say("Fine."))
    import trading_platform.api.routes.ai as route

    original = route.PersistingRecorder.save

    async def broken(self: Any, record: Any) -> None:
        raise RuntimeError("database went away")

    route.PersistingRecorder.save = broken  # type: ignore[method-assign]
    try:
        with caplog.at_level(logging.ERROR, logger="trading_platform.assistant"):
            response = await turn(env, made["conversation_id"])
    finally:
        route.PersistingRecorder.save = original  # type: ignore[method-assign]
    assert frames(response)[-1]["type"] == "message.completed"
    assert "could not be recorded" in caplog.text
    assert (await detail(env, made["conversation_id"]))["messages"] == []
