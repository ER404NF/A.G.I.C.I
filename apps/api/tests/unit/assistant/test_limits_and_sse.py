"""Per-user run limits (M10.60) and the server-sent-event frame (M10.51)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest

from trading_platform.assistant.limits import (
    LEASE_SECONDS,
    MAX_CONCURRENT_RUNS,
    MAX_RUNS_PER_WINDOW,
    WINDOW_SECONDS,
    RunLimiter,
    RunLimitExceeded,
)
from trading_platform.assistant.runs import (
    CitationAdded,
    MessageCompleted,
    MessageDelta,
    RunFailed,
    RunStarted,
    ToolCompleted,
    ToolRequested,
    Warning,
)
from trading_platform.assistant.sse import format_sse
from trading_platform.assistant.verifier import Citation

ALICE, BOB = uuid.uuid4(), uuid.uuid4()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def limiter(clock: Clock, **over: float) -> RunLimiter:
    return RunLimiter(clock=clock, **over)  # type: ignore[arg-type]


# ---- the limits ---------------------------------------------------------------------------------


def test_the_defaults_are_two_at_once_twenty_a_minute() -> None:
    assert (MAX_CONCURRENT_RUNS, MAX_RUNS_PER_WINDOW, WINDOW_SECONDS) == (2, 20, 60.0)
    assert LEASE_SECONDS == 150.0  # the 120 s turn bound and a margin
    fresh = RunLimiter()
    assert (fresh.max_concurrent, fresh.max_per_window) == (2, 20)
    assert (fresh.window_seconds, fresh.lease_seconds) == (60.0, 150.0)


def test_a_user_may_have_only_so_many_runs_at_once() -> None:
    clock = Clock()
    runs = limiter(clock, max_concurrent=2)
    first, _ = runs.acquire(ALICE), runs.acquire(ALICE)
    assert runs.in_progress(ALICE) == 2
    with pytest.raises(RunLimitExceeded) as refused:
        runs.acquire(ALICE)
    assert refused.value.reason == "too many assistant runs are in progress"
    assert refused.value.retry_after_seconds == 150.0  # when the soonest lease would expire
    first.release()
    runs.acquire(ALICE)  # the freed place is usable
    assert runs.in_progress(ALICE) == 2


def test_releasing_twice_frees_one_place_only() -> None:
    runs = limiter(Clock(), max_concurrent=2)
    one, two = runs.acquire(ALICE), runs.acquire(ALICE)
    one.release()
    one.release()
    assert runs.in_progress(ALICE) == 1
    runs.acquire(ALICE)
    with pytest.raises(RunLimitExceeded):
        runs.acquire(ALICE)
    two.release()
    assert runs.in_progress(ALICE) == 1


def test_the_wait_is_until_the_soonest_place_frees_up() -> None:
    clock = Clock()
    runs = limiter(clock, max_concurrent=2, lease_seconds=150.0)
    runs.acquire(ALICE)  # expires at 1150
    clock.now += 10
    runs.acquire(ALICE)  # expires at 1160
    with pytest.raises(RunLimitExceeded) as refused:
        runs.acquire(ALICE)
    assert refused.value.retry_after_seconds == 140.0


def test_a_user_with_no_runs_left_is_forgotten() -> None:
    runs = limiter(Clock())
    first, second = runs.acquire(ALICE), runs.acquire(ALICE)
    first.release()
    assert list(runs._active) == [ALICE]  # noqa: SLF001
    second.release()
    assert runs._active == {}  # noqa: SLF001


def test_users_do_not_share_limits() -> None:
    runs = limiter(Clock(), max_concurrent=1, max_per_window=1)
    runs.acquire(ALICE)
    runs.acquire(BOB)
    assert (runs.in_progress(ALICE), runs.in_progress(BOB)) == (1, 1)
    with pytest.raises(RunLimitExceeded):
        runs.acquire(ALICE)


def test_only_so_many_runs_may_start_in_a_window_whatever_has_finished() -> None:
    clock = Clock()
    runs = limiter(clock, max_per_window=3, window_seconds=60.0)
    for _ in range(3):
        runs.acquire(ALICE).release()
        clock.now += 10
    with pytest.raises(RunLimitExceeded) as refused:
        runs.acquire(ALICE)
    assert refused.value.reason == "too many assistant requests in a short time"
    assert refused.value.retry_after_seconds == 30.0  # until the first start leaves the window
    clock.now += 30
    runs.acquire(ALICE)  # exactly at the edge of the window: the oldest start no longer counts


def test_a_run_that_was_never_released_expires_on_its_own() -> None:
    clock = Clock()
    runs = limiter(clock, max_concurrent=1, lease_seconds=100.0)
    runs.acquire(ALICE)
    clock.now += 99
    assert runs.in_progress(ALICE) == 1
    with pytest.raises(RunLimitExceeded):
        runs.acquire(ALICE)
    clock.now += 1
    assert runs.in_progress(ALICE) == 0
    runs.acquire(ALICE)


def test_the_wait_is_never_less_than_a_second() -> None:
    clock = Clock()
    runs = limiter(clock, max_concurrent=1, lease_seconds=0.2)
    runs.acquire(ALICE)
    with pytest.raises(RunLimitExceeded) as refused:
        runs.acquire(ALICE)
    assert refused.value.retry_after_seconds == 1.0


def test_a_refused_run_costs_nothing() -> None:
    clock = Clock()
    runs = limiter(clock, max_concurrent=1, max_per_window=2, window_seconds=60.0)
    held = runs.acquire(ALICE)
    for _ in range(5):
        with pytest.raises(RunLimitExceeded):
            runs.acquire(ALICE)
    held.release()
    runs.acquire(
        ALICE
    )  # the refusals did not use the window: this is the second start, not the 7th


# ---- the frame ----------------------------------------------------------------------------------


def test_a_frame_is_an_event_line_a_data_line_and_a_blank_line() -> None:
    frame = format_sse(MessageDelta("hi"))
    assert frame == 'event: message.delta\ndata: {"type":"message.delta","text":"hi"}\n\n'


def test_a_newline_or_a_non_ascii_character_cannot_break_the_frame() -> None:
    hostile = "a\nevent: run.failed\r\ndata: x\n\n" + chr(0x2028) + chr(0x00E9)
    frame = format_sse(MessageDelta(hostile))
    assert frame.isascii() and frame.count("\n") == 3 and frame.endswith("\n\n")
    assert json.loads(frame.splitlines()[1].removeprefix("data: "))["text"] == hostile


def test_every_event_is_a_frame_with_its_own_type() -> None:
    citation = Citation("C1", "E1", "filing", "filing:1", None, None, None, None, None, None)
    events = [
        RunStarted(uuid.uuid4()),
        MessageDelta("x"),
        ToolRequested("c1", "get_visible_bars"),
        ToolCompleted("c1", "get_visible_bars", True),
        Warning("W", "careful"),
        CitationAdded(citation),
        MessageCompleted("done", "stop", None, (citation,), False),
        RunFailed("AI_X", "bad"),
    ]
    for event in events:
        frame = format_sse(event)
        head, data, blank = frame.split("\n")[:3]
        assert head == f"event: {event.type}" and blank == ""
        assert json.loads(data.removeprefix("data: "))["type"] == event.type
        assert frame.endswith("\n\n") and frame.count("\n") == 3


def test_the_time_in_a_citation_survives_the_frame() -> None:
    moment = datetime(2026, 5, 5, 8, 0, tzinfo=UTC)
    citation = Citation("C1", "E1", "news_item", "n", None, None, None, None, moment, None)
    frame = format_sse(CitationAdded(citation))
    assert (
        json.loads(frame.splitlines()[1].removeprefix("data: "))["citation"]["published_at"]
        == "2026-05-05T08:00:00Z"
    )
