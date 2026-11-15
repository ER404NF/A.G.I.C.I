"""Runs that outlive the connection that started them (M10.52, M10.100, M10.101).

A turn used to live and die with its HTTP stream: a dropped connection stopped the model. That is a
poor fit for a flaky network and for a model that takes a while, so a run now belongs to the SERVER.
``RunManager.start`` runs the orchestrator in a task of its own and keeps every event it
produces, each given a ``run_id`` and a ``sequence`` (1, 2, 3 ...). A reader attaches to the
run, from the start or from the last sequence it saw, and gets what it missed and then what
follows; any number of readers may come and go and the run goes on. Nothing here ever starts a
second model run: a reader that reconnects reads the same run.

* **Stopping is explicit.** ``cancel`` stops the task (the orchestrator closes the provider's
  stream, runs no more tools and records the run CANCELLED) and ends the event list with a
  ``run.failed`` carrying ``AI_RUN_CANCELLED``, so every reader learns how it ended.
* **A run is bounded.** It ends at the latest at the turn bound (120 s), and its place under the
  per-user limits is given back when it ENDS, not when a reader goes away.
* **Finished runs are kept a while** (five minutes) so a reader that was cut off just before the end
  can still read it, then forgotten. A run is only ever visible to the user who started it.
* **Shutdown cancels what is still running** so the application can stop.

Everything is in this process's memory, like the limiter: a second process would need shared state.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from trading_platform.assistant.runs import FailureCode, RunEvent, RunStarted, event_to_dict

log = logging.getLogger("trading_platform.assistant")

RETAIN_SECONDS = 300.0
CANCELLED_MESSAGE = "The run was stopped."
INTERNAL_MESSAGE = "The assistant failed. Nothing was changed."


@dataclass(eq=False)
class ActiveRun:
    """One run and everything it has said so far."""

    user_id: uuid.UUID
    run_id: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    finished: bool = False
    finished_at: float | None = None
    task: asyncio.Task[None] | None = None
    _waiters: list[asyncio.Future[None]] = field(default_factory=list)

    def wake(self) -> None:
        waiters, self._waiters = self._waiters, []
        for waiter in waiters:
            if not waiter.done():
                waiter.set_result(None)


class RunManager:
    def __init__(
        self, *, retain_seconds: float = RETAIN_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._retain = retain_seconds
        self._clock = clock
        self._runs: dict[str, ActiveRun] = {}
        self._running: set[ActiveRun] = set()

    # -- starting and finding ---------------------------------------------------------------------
    def start(
        self,
        user_id: uuid.UUID,
        produce: Callable[[], AsyncIterator[RunEvent]],
        *,
        release: Callable[[], None],
    ) -> ActiveRun:
        """Run ``produce()`` (the orchestrator's events) in a task of its own. ``release`` is called
        once, when the run has ended, to give back its place under the limits."""

        self._forget_old()
        run = ActiveRun(user_id)
        self._running.add(run)
        run.task = asyncio.create_task(self._pump(run, produce, release))
        return run

    def get(self, run_id: str, user_id: uuid.UUID) -> ActiveRun | None:
        """The run, if it exists and is this user's; someone else's is exactly as absent."""

        self._forget_old()
        run = self._runs.get(run_id)
        return run if run is not None and run.user_id == user_id else None

    @property
    def active(self) -> int:
        """Runs still going."""

        return len(self._running)

    @property
    def held(self) -> int:
        """Runs that can still be read (going, or finished and not yet forgotten)."""

        return len(self._runs)

    # -- reading ----------------------------------------------------------------------------------
    async def subscribe(self, run: ActiveRun, after: int = 0) -> AsyncIterator[dict[str, Any]]:
        """The events with a sequence greater than ``after``, then each new one, until the run ends.
        Leaving early (a closed connection) changes nothing about the run."""

        if after < 0:
            raise ValueError("after is a sequence number: 0 or more")
        index = after
        while True:
            while index < len(run.events):
                yield run.events[index]
                index += 1
            if run.finished:
                return
            waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            run._waiters.append(waiter)  # noqa: SLF001
            await waiter

    # -- stopping ---------------------------------------------------------------------------------
    async def cancel(self, run: ActiveRun) -> bool:
        """Stop the run and wait until it has ended. True if it was still running."""

        if run.finished or run.task is None:
            return False
        run.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await run.task
        return True

    async def shutdown(self) -> None:
        """Stop every run that is still going (the application is stopping)."""

        tasks = [run.task for run in list(self._running) if run.task is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    # -- the task that runs a run -----------------------------------------------------------------
    async def _pump(
        self,
        run: ActiveRun,
        produce: Callable[[], AsyncIterator[RunEvent]],
        release: Callable[[], None],
    ) -> None:
        try:
            async for event in produce():
                self._append(run, event)
        except asyncio.CancelledError:
            self._say(run, "run.failed", code=FailureCode.CANCELLED, message=CANCELLED_MESSAGE)
        except Exception:
            log.exception("assistant run %s failed unexpectedly", run.run_id)
            self._say(run, "run.failed", code=FailureCode.INTERNAL, message=INTERNAL_MESSAGE)
        finally:
            run.finished = True
            run.finished_at = self._clock()
            self._running.discard(run)
            run.wake()
            release()

    def _append(self, run: ActiveRun, event: RunEvent) -> None:
        if isinstance(event, RunStarted):
            run.run_id = str(event.run_id)
            self._runs[run.run_id] = run
        self._record(run, event_to_dict(event))

    def _say(self, run: ActiveRun, kind: str, **fields: Any) -> None:
        """An event the manager itself has to add (a run that was stopped or that broke)."""

        self._record(run, {"type": kind, **fields})

    def _record(self, run: ActiveRun, body: dict[str, Any]) -> None:
        body["run_id"] = run.run_id
        body["sequence"] = len(run.events) + 1
        run.events.append(body)
        run.wake()

    def _forget_old(self) -> None:
        now = self._clock()
        for run_id, run in list(self._runs.items()):
            if run.finished_at is not None and now - run.finished_at > self._retain:
                del self._runs[run_id]
