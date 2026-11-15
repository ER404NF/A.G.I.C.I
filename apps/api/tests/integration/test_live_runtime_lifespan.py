"""The live runtime inside the real API process: started and stopped by the app's lifespan
(CLOSEOUT 04-03; M4.66-M4.67; ADR-0082).

The settings fixture's database password is one no PostgreSQL role accepts (see ``test_main.py``),
so the real runtime built here truly cannot take its lease: that is the case a deployment meets
when its database is down, and the API must start, serve, report it and stop all the same."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from trading_platform import main as main_module
from trading_platform.main import create_app


def wait_for(check: Callable[[], bool], what: str, within: float = 10.0) -> None:
    deadline = time.monotonic() + within
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError(f"did not happen within {within}s: {what}")
        time.sleep(0.02)


class FakeRuntime:
    """Records how the lifespan drives a runtime."""

    def __init__(self, *, crash: bool = False, ignore_stop: bool = False) -> None:
        self.log: list[str] = []
        self.crash = crash
        self.ignore_stop = ignore_stop
        self._stop = asyncio.Event()

    def attach(self) -> None:
        self.log.append("attach")

    async def run(self) -> None:
        self.log.append("run")
        if self.crash:
            raise RuntimeError("the runtime blew up")
        if self.ignore_stop:
            await asyncio.sleep(3600)
        await self._stop.wait()
        self.log.append("ended")

    def stop(self) -> None:
        self.log.append("stop")
        self._stop.set()

    def status(self) -> dict[str, Any]:
        return {}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Callable[..., FakeRuntime]:
    made: list[FakeRuntime] = []

    def install(**kwargs: bool) -> FakeRuntime:
        runtime = FakeRuntime(**kwargs)
        made.append(runtime)
        monkeypatch.setattr(main_module, "build_live_runtime", lambda *a, **k: runtime)
        return runtime

    return install


def test_the_runtime_is_off_when_the_setting_is_off(settings_factory) -> None:  # type: ignore[no-untyped-def]
    app = create_app(settings_factory(app_env="test", market_data_live_enabled=False))
    with TestClient(app) as client:
        assert app.state.live_runtime is None
        assert client.get("/health/live").status_code == 200


def test_the_lifespan_attaches_runs_and_stops_the_runtime_in_that_order(
    settings_factory, fake
) -> None:  # type: ignore[no-untyped-def]
    runtime = fake()
    app = create_app(settings_factory(app_env="test", market_data_live_enabled=True))
    with TestClient(app) as client:
        wait_for(lambda: "run" in runtime.log, "the runtime task started")
        assert app.state.live_runtime is runtime
        assert runtime.log[:2] == ["attach", "run"]  # listening to the bus BEFORE it runs
        assert client.get("/health/live").status_code == 200
    assert runtime.log == ["attach", "run", "stop", "ended"]  # asked to stop, and it finished


def test_a_runtime_that_crashes_does_not_take_the_api_down(settings_factory, fake, caplog) -> None:  # type: ignore[no-untyped-def]
    runtime = fake(crash=True)
    app = create_app(settings_factory(app_env="test", market_data_live_enabled=True))
    with caplog.at_level("ERROR"), TestClient(app) as client:
        wait_for(lambda: "run" in runtime.log, "the runtime task started")
        assert client.get("/health/live").status_code == 200  # the HTTP API is unaffected
    assert any("live market-data runtime ended with an error" in r.message for r in caplog.records)


def test_a_runtime_that_will_not_stop_is_cancelled_after_the_grace(
    settings_factory, fake, monkeypatch, caplog
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(main_module, "LIVE_RUNTIME_STOP_GRACE_SECONDS", 0.2)
    runtime = fake(ignore_stop=True)
    app = create_app(settings_factory(app_env="test", market_data_live_enabled=True))
    started = time.monotonic()
    with caplog.at_level("WARNING"), TestClient(app):
        wait_for(lambda: "run" in runtime.log, "the runtime task started")
    assert time.monotonic() - started < 10  # shutdown did not hang for the 3600 s sleep
    assert any("did not stop in time" in r.message for r in caplog.records)


def test_with_an_unreachable_database_the_api_starts_serves_reports_it_and_stops(
    settings_factory,
) -> None:  # type: ignore[no-untyped-def]
    app = create_app(settings_factory(app_env="test", market_data_live_enabled=True))
    started = time.monotonic()
    with TestClient(app) as client:
        runtime = app.state.live_runtime
        assert runtime is not None
        wait_for(lambda: runtime.lease_error is not None, "the failed lease attempt is reported")
        status = runtime.status()
        assert status["owner"] is False
        assert status["lease_error"].isidentifier()  # an exception TYPE name, never a message
        assert client.get("/health/live").status_code == 200
        # no provider connection was attempted: nobody is subscribed and there is no lease
        assert all(p["state"] == "IDLE" for p in status["providers"])
    assert time.monotonic() - started < 30  # and it stopped cleanly
