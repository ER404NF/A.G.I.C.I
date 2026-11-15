"""Reading a run again and stopping it over HTTP (M10.52, M10.100, M10.101).

The model is a script; the routes, the owner and CSRF checks, the run manager, the store and the
real tables are not. A "dropped connection" cannot be made with the in-process transport, so what
the manager does when a reader leaves is pinned in ``test_run_manager``; here is what a returning
reader and a stop look like on the wire.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from tests.integration import test_ai_turn_postgres as turn_support
from tests.integration.conftest import Factory
from tests.integration.test_ai_turn_postgres import BASE, Env, ask, frames
from tests.unit.assistant.test_orchestrator import say
from trading_platform.assistant.persistence.models import AiRun
from trading_platform.assistant.providers.base import ProviderError, ProviderErrorCode

env = turn_support.env  # the same app, owner and scripted model as the turn tests


def runs(run_id: str, suffix: str = "events") -> str:
    return f"/api/v1/ai/runs/{run_id}/{suffix}"


async def finished_run(env: Env) -> tuple[str, list[dict[str, Any]]]:
    env.script(say("Quiet today."))
    events = frames(await ask(env))
    return events[0]["run_id"], events


async def a_run_in_progress(env: Env) -> tuple[asyncio.Task[httpx.Response], str]:
    """A turn whose model takes a long time: the request in a task, and the run's id once the server
    has announced it."""

    env.script(say("A slow answer."))
    env.provider.delay_seconds = 30
    task = asyncio.create_task(ask(env))
    for _ in range(200):
        await asyncio.sleep(0.02)
        known = [run for run in env.manager._runs.values() if not run.finished]  # noqa: SLF001
        if known and known[0].run_id is not None:
            return task, known[0].run_id
    raise AssertionError("the run never started")


# ---- the events of a turn are numbered ----------------------------------------------------------


async def test_every_event_of_a_turn_has_its_run_and_a_sequence_and_the_frame_says_so(
    env: Env,
) -> None:
    _, events = await finished_run(env)
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert len({e["run_id"] for e in events}) == 1
    assert events[0]["type"] == "run.started" and events[0]["run_id"] == events[0]["run_id"]
    assert events[-1]["type"] == "message.completed"


# ---- a returning reader --------------------------------------------------------------------------


async def test_a_reader_that_returns_gets_what_it_missed_and_nothing_twice(env: Env) -> None:
    run_id, events = await finished_run(env)
    again = await env.client.get(runs(run_id), params={"after": 2})
    assert again.status_code == 200
    assert again.headers["content-type"].startswith("text/event-stream")
    assert again.headers["cache-control"] == "no-store"
    assert frames(again) == events[2:]  # exactly the events with a sequence above 2


async def test_the_whole_run_can_be_read_again_from_the_start(env: Env) -> None:
    run_id, events = await finished_run(env)
    assert frames(await env.client.get(runs(run_id))) == events


async def test_a_reader_that_saw_everything_gets_nothing_more(env: Env) -> None:
    run_id, events = await finished_run(env)
    done = await env.client.get(runs(run_id), params={"after": len(events)})
    assert done.status_code == 200 and done.text == ""


async def test_the_browsers_own_last_event_id_is_honoured(env: Env) -> None:
    run_id, events = await finished_run(env)
    resumed = await env.client.get(runs(run_id), headers={"Last-Event-ID": "1"})
    assert frames(resumed) == events[1:]
    ahead = await env.client.get(runs(run_id), params={"after": 3}, headers={"Last-Event-ID": "2"})
    assert frames(ahead) == events[3:]  # the further of the two wins
    ignored = await env.client.get(runs(run_id), headers={"Last-Event-ID": "not-a-number"})
    assert frames(ignored) == events


@pytest.mark.parametrize("after", [-1, "x", 1_000_001])
async def test_a_bad_sequence_is_a_validation_error(env: Env, after: Any) -> None:
    run_id, _ = await finished_run(env)
    response = await env.client.get(runs(run_id), params={"after": after})
    assert response.status_code == 422


async def test_reading_again_never_asks_the_model_again(env: Env) -> None:
    run_id, _ = await finished_run(env)
    asked = len(env.provider.requests)
    await env.client.get(runs(run_id))
    await env.client.get(runs(run_id), params={"after": 1})
    assert len(env.provider.requests) == asked  # no second run, however often it is read


# ---- who may read or stop a run ------------------------------------------------------------------


async def test_a_run_that_is_not_there_or_not_yours_is_a_404_either_way(env: Env) -> None:
    run_id, _ = await finished_run(env)
    other = httpx.AsyncClient(transport=env.client._transport, base_url=BASE)  # noqa: SLF001
    try:
        anonymous = await other.get(runs(run_id))
        assert anonymous.status_code in (401, 403)
    finally:
        await other.aclose()
    missing = str(uuid.uuid4())
    for url, method in ((runs(missing), "GET"), (runs(missing, "cancel"), "POST")):
        response = await env.client.request(method, url, headers=env.csrf)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    # a run that belongs to another user is exactly as absent: forge one for somebody else
    run = env.manager._runs[run_id]  # noqa: SLF001
    run.user_id = uuid.uuid4()
    theirs = await env.client.get(runs(run_id))
    theirs_cancel = await env.client.post(runs(run_id, "cancel"), headers=env.csrf)
    assert theirs.status_code == theirs_cancel.status_code == 404
    assert theirs.json()["error"]["message"] == "Run not found."


async def test_a_run_id_must_be_an_id(env: Env) -> None:
    assert (await env.client.get(runs("not-an-id"))).status_code == 422
    assert (await env.client.post(runs("not-an-id", "cancel"), headers=env.csrf)).status_code == 422


async def test_stopping_a_run_needs_the_csrf_token(env: Env) -> None:
    run_id, _ = await finished_run(env)
    response = await env.client.post(runs(run_id, "cancel"))
    assert response.status_code == 403 and response.json()["error"]["code"] == "CSRF_INVALID"


# ---- stopping -----------------------------------------------------------------------------------


async def test_stopping_a_run_in_progress_ends_it_with_a_named_failure_for_every_reader(
    env: Env, factory: Factory
) -> None:
    started, run_id = await a_run_in_progress(env)
    watcher = asyncio.create_task(env.client.get(runs(run_id)))  # a second reader of the same run
    await asyncio.sleep(0.05)
    assert env.limiter.in_progress(env.owner) == 1  # it holds its place while it runs

    stopped = await env.client.post(runs(run_id, "cancel"), headers=env.csrf)
    assert stopped.status_code == 202
    assert stopped.json() == {"run_id": run_id, "state": "STOPPED"}

    first = frames(await asyncio.wait_for(started, 5))
    second = frames(await asyncio.wait_for(watcher, 5))
    assert [e["type"] for e in first] == ["run.started", "run.failed"]
    assert second == first  # both readers were told the same thing
    assert first[-1]["code"] == "AI_RUN_CANCELLED" and first[-1]["sequence"] == 2
    assert env.limiter.in_progress(env.owner) == 0  # the place is back
    async with factory() as session:
        (record,) = (await session.execute(select(AiRun))).scalars().all()
    assert (record.status, str(record.run_id)) == ("CANCELLED", run_id)  # the audit says so too
    assert env.provider.cancelled == 1  # the model's stream was closed


async def test_stopping_a_run_that_has_ended_says_so_and_changes_nothing(env: Env) -> None:
    run_id, events = await finished_run(env)
    response = await env.client.post(runs(run_id, "cancel"), headers=env.csrf)
    assert response.status_code == 202
    assert response.json() == {"run_id": run_id, "state": "ALREADY_ENDED"}
    assert frames(await env.client.get(runs(run_id))) == events  # no failure was added


async def test_a_second_run_may_start_once_the_first_was_stopped(env: Env) -> None:
    env.limiter.max_concurrent = 1
    started, run_id = await a_run_in_progress(env)
    refused = await ask(env)
    assert refused.status_code == 429  # the first still holds its place
    await env.client.post(runs(run_id, "cancel"), headers=env.csrf)
    await asyncio.wait_for(started, 5)
    env.script(say("Fine."))
    assert (await ask(env)).status_code == 200


# ---- a run that breaks --------------------------------------------------------------------------


async def test_a_model_that_cannot_be_reached_is_a_named_event_not_a_broken_connection(
    env: Env,
) -> None:
    env.script(ProviderError(ProviderErrorCode.UNAVAILABLE, "down"))
    events = frames(await ask(env))
    assert [e["type"] for e in events] == ["run.started", "run.failed"]
    assert events[-1]["code"] == "AI_ASSISTANT_DEGRADED"
    run_id = events[0]["run_id"]
    assert frames(await env.client.get(runs(run_id), params={"after": 1})) == events[1:]
