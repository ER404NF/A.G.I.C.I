"""Runs that outlive the connection that started them (M10.52, M10.100, M10.101).

The producer is a script of events (or the real orchestrator over the scripted model); what is
pinned is what a reader sees: every event numbered, a late or returning reader getting exactly
what it missed, readers coming and going without touching the run, a stop that ends the list with
a name, and the place under the limits given back once.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from tests.unit.assistant.test_orchestrator import USER, Harness, ask_for, say, turn
from trading_platform.assistant.run_manager import (
    CANCELLED_MESSAGE,
    INTERNAL_MESSAGE,
    RETAIN_SECONDS,
    ActiveRun,
    RunManager,
)
from trading_platform.assistant.runs import (
    FailureCode,
    MessageCompleted,
    MessageDelta,
    RunEvent,
    RunStarted,
)

RUN = uuid.uuid4()
OWNER = uuid.uuid4()


def script(*events: RunEvent) -> Callable[[], AsyncIterator[RunEvent]]:
    async def produce() -> AsyncIterator[RunEvent]:
        for event in events:
            yield event

    return produce


def gated(*before: RunEvent, after: tuple[RunEvent, ...] = ()) -> tuple[Any, asyncio.Event]:
    """A producer that says ``before``, waits for the gate, then says ``after``."""

    gate = asyncio.Event()

    async def produce() -> AsyncIterator[RunEvent]:
        for event in before:
            yield event
        await gate.wait()
        for event in after:
            yield event

    return produce, gate


class Counter:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1


async def read(manager: RunManager, run: ActiveRun, after: int = 0) -> list[dict[str, Any]]:
    return [body async for body in manager.subscribe(run, after)]


async def ended(run: ActiveRun) -> None:
    assert run.task is not None
    await asyncio.wait_for(asyncio.shield(run.task), 2)


def types(bodies: list[dict[str, Any]]) -> list[str]:
    return [body["type"] for body in bodies]


# ---- what a reader sees -------------------------------------------------------------------------


async def test_every_event_carries_its_run_and_a_sequence_from_one() -> None:
    manager = RunManager()
    run = manager.start(
        OWNER,
        script(
            RunStarted(RUN), MessageDelta("Hi"), MessageCompleted("Hi", "stop", None, (), False)
        ),
        release=Counter(),
    )
    bodies = await read(manager, run)
    assert types(bodies) == ["run.started", "message.delta", "message.completed"]
    assert [b["sequence"] for b in bodies] == [1, 2, 3]
    assert {b["run_id"] for b in bodies} == {str(RUN)}
    assert bodies[1]["text"] == "Hi"  # the event's own fields are untouched


async def test_a_reader_that_comes_late_gets_everything_and_one_that_returns_gets_the_rest() -> (
    None
):
    manager = RunManager()
    run = manager.start(
        OWNER,
        script(RunStarted(RUN), MessageDelta("a"), MessageDelta("b"), MessageDelta("c")),
        release=Counter(),
    )
    await ended(run)
    assert [b["sequence"] for b in await read(manager, run)] == [1, 2, 3, 4]
    assert [b["sequence"] for b in await read(manager, run, after=2)] == [3, 4]
    assert await read(manager, run, after=4) == []  # nothing missed
    assert await read(manager, run, after=99) == []  # a sequence beyond the end is just nothing


async def test_a_reader_sees_new_events_as_they_are_produced() -> None:
    manager = RunManager()
    produce, gate = gated(RunStarted(RUN), after=(MessageDelta("later"),))
    run = manager.start(OWNER, produce, release=Counter())
    seen: list[dict[str, Any]] = []

    async def follow() -> None:
        async for body in manager.subscribe(run):
            seen.append(body)

    follower = asyncio.create_task(follow())
    await asyncio.sleep(0.05)
    assert types(seen) == ["run.started"] and not follower.done()  # waiting, not finished
    gate.set()
    await asyncio.wait_for(follower, 2)
    assert types(seen) == ["run.started", "message.delta"]


async def test_several_readers_see_the_same_events() -> None:
    manager = RunManager()
    produce, gate = gated(RunStarted(RUN), after=(MessageDelta("x"),))
    run = manager.start(OWNER, produce, release=Counter())
    readers = [asyncio.create_task(read(manager, run)) for _ in range(3)]
    await asyncio.sleep(0.05)
    gate.set()
    results = await asyncio.wait_for(asyncio.gather(*readers), 2)
    assert results[0] == results[1] == results[2] and len(results[0]) == 2


async def test_a_reader_that_leaves_early_does_not_stop_the_run() -> None:
    manager = RunManager()
    release = Counter()
    produce, gate = gated(RunStarted(RUN), after=(MessageDelta("still here"),))
    run = manager.start(OWNER, produce, release=release)
    stream = manager.subscribe(run)
    first = await anext(stream)
    assert first["type"] == "run.started"
    await stream.aclose()  # the connection closed
    assert not run.finished and release.calls == 0
    gate.set()
    await ended(run)
    assert types(await read(manager, run, after=1)) == ["message.delta"]  # it carried on


async def test_a_negative_sequence_is_refused() -> None:
    manager = RunManager()
    run = manager.start(OWNER, script(RunStarted(RUN)), release=Counter())
    with pytest.raises(ValueError, match="0 or more"):
        await read(manager, run, after=-1)


# ---- the place under the limits -----------------------------------------------------------------


async def test_the_place_is_given_back_once_when_the_run_ends() -> None:
    manager = RunManager()
    release = Counter()
    produce, gate = gated(RunStarted(RUN))
    run = manager.start(OWNER, produce, release=release)
    await asyncio.sleep(0.05)
    assert release.calls == 0 and manager.active == 1  # in progress: still holds its place
    gate.set()
    await ended(run)
    assert release.calls == 1 and manager.active == 0 and run.finished


async def test_a_producer_that_breaks_ends_the_run_with_a_named_failure_and_gives_the_place_back(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def produce() -> AsyncIterator[RunEvent]:
        yield RunStarted(RUN)
        raise RuntimeError("the connection to the model could not be opened")

    manager = RunManager()
    release = Counter()
    run = manager.start(OWNER, produce, release=release)
    bodies = await read(manager, run)
    assert types(bodies) == ["run.started", "run.failed"]
    failure = bodies[1]
    assert failure["code"] == FailureCode.INTERNAL and failure["message"] == INTERNAL_MESSAGE
    assert failure["sequence"] == 2 and failure["run_id"] == str(RUN)
    assert "could not be opened" not in str(bodies)  # the exception text never reaches a reader
    assert "failed unexpectedly" in caplog.text and release.calls == 1


async def test_a_producer_that_breaks_before_saying_anything_still_tells_its_reader() -> None:
    async def produce() -> AsyncIterator[RunEvent]:
        raise RuntimeError("no model")
        yield RunStarted(RUN)  # pragma: no cover

    manager = RunManager()
    run = manager.start(OWNER, produce, release=Counter())
    bodies = await read(manager, run)
    assert types(bodies) == ["run.failed"] and bodies[0]["sequence"] == 1
    assert bodies[0]["run_id"] is None  # no run was ever announced
    assert manager.get("anything", OWNER) is None


# ---- stopping -----------------------------------------------------------------------------------


async def test_cancel_stops_the_run_and_ends_the_list_with_a_named_failure() -> None:
    manager = RunManager()
    release = Counter()
    produce, _ = gated(RunStarted(RUN))
    run = manager.start(OWNER, produce, release=release)
    await asyncio.sleep(0.05)
    assert await manager.cancel(run) is True
    assert run.finished and release.calls == 1
    bodies = await read(manager, run)
    assert types(bodies) == ["run.started", "run.failed"]
    assert bodies[1]["code"] == FailureCode.CANCELLED == "AI_RUN_CANCELLED"
    assert bodies[1]["message"] == CANCELLED_MESSAGE and bodies[1]["sequence"] == 2


async def test_cancelling_a_run_that_has_ended_does_nothing() -> None:
    manager = RunManager()
    release = Counter()
    run = manager.start(OWNER, script(RunStarted(RUN)), release=release)
    await ended(run)
    assert await manager.cancel(run) is False
    assert types(await read(manager, run)) == ["run.started"]  # no stray failure was added
    assert release.calls == 1


async def test_a_reader_waiting_when_the_run_is_cancelled_is_told() -> None:
    manager = RunManager()
    produce, _ = gated(RunStarted(RUN))
    run = manager.start(OWNER, produce, release=Counter())
    follower = asyncio.create_task(read(manager, run))
    await asyncio.sleep(0.05)
    await manager.cancel(run)
    bodies = await asyncio.wait_for(follower, 2)
    assert types(bodies) == ["run.started", "run.failed"]


async def test_shutdown_stops_every_run_that_is_still_going() -> None:
    manager = RunManager()
    releases = [Counter(), Counter()]
    runs = []
    for release in releases:
        produce, _ = gated(RunStarted(uuid.uuid4()))
        runs.append(manager.start(OWNER, produce, release=release))
    await asyncio.sleep(0.05)
    finished = manager.start(OWNER, script(RunStarted(uuid.uuid4())), release=Counter())
    await ended(finished)
    await manager.shutdown()
    assert all(run.finished for run in runs) and [r.calls for r in releases] == [1, 1]
    assert [types(await read(manager, run)) for run in runs] == [["run.started", "run.failed"]] * 2
    assert manager.active == 0


# ---- finding a run ------------------------------------------------------------------------------


async def test_a_run_is_found_by_its_id_for_its_own_user_only() -> None:
    manager = RunManager()
    run = manager.start(OWNER, script(RunStarted(RUN)), release=Counter())
    await ended(run)
    assert manager.get(str(RUN), OWNER) is run
    assert manager.get(str(RUN), uuid.uuid4()) is None  # someone else's is exactly as absent
    assert manager.get(str(uuid.uuid4()), OWNER) is None


async def test_a_run_is_findable_as_soon_as_it_has_been_announced_and_while_it_goes_on() -> None:
    manager = RunManager()
    produce, gate = gated(RunStarted(RUN))
    run = manager.start(OWNER, produce, release=Counter())
    await asyncio.sleep(0.05)
    assert manager.get(str(RUN), OWNER) is run and not run.finished
    gate.set()
    await ended(run)


async def test_a_finished_run_is_kept_a_while_and_then_forgotten() -> None:
    now = [100.0]
    manager = RunManager(retain_seconds=300, clock=lambda: now[0])
    run = manager.start(OWNER, script(RunStarted(RUN)), release=Counter())
    await ended(run)
    now[0] += 299
    assert manager.get(str(RUN), OWNER) is run  # still there, a reader may be late
    now[0] += 2
    assert manager.get(str(RUN), OWNER) is None  # five minutes have passed since it ended


async def test_a_finished_run_is_kept_for_five_minutes_by_default_and_exactly_that_long() -> None:
    assert RETAIN_SECONDS == 300.0
    now = [0.0]
    manager = RunManager(clock=lambda: now[0])  # the default retention
    run = manager.start(OWNER, script(RunStarted(RUN)), release=Counter())
    await ended(run)
    now[0] += RETAIN_SECONDS  # exactly five minutes after it ended: still there
    assert manager.get(str(RUN), OWNER) is run
    now[0] += 0.5
    assert manager.get(str(RUN), OWNER) is None


async def test_starting_a_run_forgets_the_runs_that_have_been_kept_long_enough() -> None:
    now = [0.0]
    manager = RunManager(retain_seconds=10, clock=lambda: now[0])
    old = manager.start(OWNER, script(RunStarted(uuid.uuid4())), release=Counter())
    await ended(old)
    assert manager.held == 1
    now[0] += 11
    fresh = manager.start(OWNER, script(RunStarted(uuid.uuid4())), release=Counter())
    await ended(fresh)
    assert manager.held == 1  # the old one went when the new one began, nobody had to ask for it


async def test_a_run_that_is_still_going_is_never_forgotten() -> None:
    now = [100.0]
    manager = RunManager(retain_seconds=300, clock=lambda: now[0])
    produce, gate = gated(RunStarted(RUN))
    run = manager.start(OWNER, produce, release=Counter())
    await asyncio.sleep(0.05)
    now[0] += 10_000
    assert manager.get(str(RUN), OWNER) is run
    gate.set()
    await ended(run)


# ---- with the real orchestrator -----------------------------------------------------------------


async def test_the_orchestrators_events_come_numbered_in_order() -> None:
    h = Harness(ask_for(("echo", '{"text": "hi"}')), say("Done."))
    manager = RunManager()
    run = manager.start(USER.user_id, lambda: h.orchestrator.run(turn()), release=Counter())
    bodies = await read(manager, run)
    assert types(bodies)[0] == "run.started" and types(bodies)[-1] == "message.completed"
    assert "tool.requested" in types(bodies) and "tool.completed" in types(bodies)
    assert [b["sequence"] for b in bodies] == list(range(1, len(bodies) + 1))
    assert len({b["run_id"] for b in bodies}) == 1
    assert manager.get(bodies[0]["run_id"], USER.user_id) is run


async def test_cancelling_a_real_run_records_it_cancelled_and_closes_the_models_stream() -> None:
    h = Harness(say("a slow answer"))
    h.provider.delay_seconds = 30
    manager = RunManager()
    run = manager.start(USER.user_id, lambda: h.orchestrator.run(turn()), release=Counter())
    await asyncio.sleep(0.1)
    await manager.cancel(run)
    assert h.record.status.value == "CANCELLED"  # type: ignore[union-attr]
    assert h.provider.cancelled == 1
    assert types(await read(manager, run))[-1] == "run.failed"
