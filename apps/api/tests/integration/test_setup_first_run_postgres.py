"""First run, password reset, keys and restart of the installed app, on a real database."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.core.clock import FrozenClock
from trading_platform.core.config import Settings, get_settings, writable_settings_file
from trading_platform.db.models import AuditEvent, AuthSession, Job, User
from trading_platform.main import create_app

PORT = 47998
BASE = f"http://127.0.0.1:{PORT}"
TOKEN, RESET = "first-run-token", "reset-token"
OWNER = {"email": "Owner@Example.com", "password": "correct horse battery"}
API = "/api/v1"


@dataclass
class World:
    client: httpx.AsyncClient
    app: Any
    factory: Factory
    clock: FrozenClock
    folder: Path

    async def post(self, path: str, body: object = None, **headers: str) -> httpx.Response:
        csrf = self.client.cookies.get("trading_csrf") or next(
            (v for k, v in self.client.cookies.items() if "csrf" in k), ""
        )
        sent = {"Origin": BASE, "X-CSRF-Token": csrf, **headers}
        return await self.client.post(f"{API}{path}", json=body, headers=sent)

    async def create_owner(self, **changes: str) -> httpx.Response:
        return await self.post("/setup/owner", {"token": TOKEN, **OWNER, **changes})

    async def login(self, password: str = OWNER["password"]) -> int:
        body = {"email": "owner@example.com", "password": password}
        return (await self.post("/auth/login", body)).status_code

    def allow_reset(self, *, seconds: int = 900, token: str = RESET) -> Path:
        path = self.folder / "password_reset.json"
        digest = hashlib.sha256(token.encode()).hexdigest()
        end = int(self.clock.now().timestamp()) + seconds
        path.write_text(json.dumps({"token_sha256": digest, "expires_at": end}), "utf-8")
        return path

    async def reset(
        self,
        token: str = RESET,
        password: str = "a new password",  # noqa: S107
    ) -> httpx.Response:
        return await self.post("/setup/reset-password", {"token": token, "password": password})

    async def events(self) -> list[str]:
        async with self.factory() as session:
            rows = await session.scalars(select(AuditEvent))
            return [f"{row.category}.{row.operation}" for row in rows]


@pytest.fixture
async def world(  # type: ignore[no-untyped-def]
    settings_factory, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request
) -> AsyncIterator[World]:
    from tests.unit.auth.fakes import T0

    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("x", "utf-8")
    desktop = getattr(request, "param", True)
    settings = settings_factory(
        app_host="127.0.0.1",
        app_port=PORT,
        app_frontend_origin=BASE,
        desktop_mode=desktop,
        desktop_web_root=web,
        desktop_owner_token_sha256=hashlib.sha256(TOKEN.encode()).hexdigest(),
        desktop_reset_file=tmp_path / "password_reset.json",
        session_cookie_name="agici_session",
        session_cookie_secure=False,
    )
    # both: the variable is read when the module loads, the test must never reach the real .env
    monkeypatch.setenv("AGICI_SETTINGS_FILE", str(tmp_path / "settings.env"))
    monkeypatch.setitem(Settings.model_config, "env_file", str(tmp_path / "settings.env"))
    for name in ("TIINGO_API_KEY", "NVIDIA_API_KEY", "SEC_USER_AGENT_CONTACT_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    app = create_app(settings)
    app.state.session_factory = factory
    clock = FrozenClock(T0)

    async def _db():  # type: ignore[no-untyped-def]
        async with factory() as session:
            yield session

    app.dependency_overrides.update(
        {get_db: _db, get_clock: lambda: clock, get_settings: lambda: settings}
    )
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        yield World(client, app, factory, clock, tmp_path)


async def test_the_first_owner_is_created_once_with_the_launchers_token(world: World) -> None:
    first = f"{API}/setup/first-run"
    assert (await world.client.get(first)).json() == {"desktop": True, "owner_required": True}
    assert (await world.create_owner(token="wrong")).status_code == 403
    assert (await world.create_owner(email="nobody")).status_code == 422
    assert (await world.create_owner(password="short")).status_code == 422
    created = await world.create_owner()
    assert created.status_code == 201 and created.json() == {"email": "owner@example.com"}
    assert (await world.create_owner(email="second@example.com")).status_code == 409
    assert (await world.client.get(first)).json()["owner_required"] is False
    assert await world.login() == 200
    events = await world.events()
    assert events.count("owner.create_rejected") == events.count("owner.created") == 1


async def test_two_first_owners_at_the_same_moment_make_one(world: World) -> None:
    answers = await asyncio.gather(*(world.create_owner(email=f"o{n}@x.org") for n in range(5)))
    assert sorted(a.status_code for a in answers) == [201, 409, 409, 409, 409]
    async with world.factory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1


async def test_guessing_the_token_is_stopped_and_another_site_cannot_try(world: World) -> None:
    assert (
        await world.post("/setup/owner", {"token": TOKEN, **OWNER}, Origin="http://x.org")
    ).status_code == 403
    for _ in range(5):
        assert (await world.create_owner(token="wrong")).status_code == 403
    blocked = await world.create_owner()  # even the right one, for a while
    assert blocked.status_code == 429
    assert blocked.json()["error"]["details"]["retry_after_seconds"] > 0


async def test_a_reset_changes_the_password_ends_sessions_and_works_once(world: World) -> None:
    await world.create_owner()
    assert await world.login() == 200
    request = world.allow_reset()
    assert (await world.reset(token="wrong")).status_code == 403
    assert (await world.reset(password="short")).status_code == 422
    assert request.exists()
    done = await world.reset()
    assert done.status_code == 204 and done.content == b"" and not request.exists()
    assert (await world.client.get(f"{API}/auth/me")).status_code == 401
    assert (await world.reset()).status_code == 403
    assert await world.login() == 401 and await world.login("a new password") == 200
    events = await world.events()
    assert "owner.recovery_rejected" in events and "owner.recovered" in events
    async with world.factory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1
        open_ones = (
            select(func.count()).select_from(AuthSession).where(AuthSession.revoked_at.is_(None))
        )
        assert await session.scalar(open_ones) == 1  # only the new sign-in


async def test_without_the_launcher_nothing_can_be_reset(world: World) -> None:
    await world.create_owner()
    assert (await world.reset()).status_code == 403  # nobody started it with --reset-password
    assert (await world.reset(token=TOKEN)).status_code == 403  # the first-run token is no use
    world.allow_reset(seconds=0)
    assert (await world.reset()).status_code == 403  # too late
    for damaged in ("", "[]", '{"token_sha256": 1, "expires_at": "x"}', '{"token_sha256": "é"}'):
        (world.folder / "password_reset.json").write_text(damaged, "utf-8")
        assert (await world.reset()).status_code in (403, 429)
    assert await world.login() == 200


async def test_one_token_resets_once_even_when_used_twice_at_the_same_moment(world: World) -> None:
    await world.create_owner()
    world.allow_reset()
    answers = await asyncio.gather(*(world.reset(password=f"new password {n}") for n in range(3)))
    assert sorted(a.status_code for a in answers) == [204, 403, 403]


async def test_a_reset_lifts_the_block_of_too_many_wrong_passwords(world: World) -> None:
    await world.create_owner()
    while await world.login("not it") != 429:
        pass
    world.allow_reset()
    assert (await world.reset()).status_code == 204
    assert await world.login("a new password") == 200


async def test_a_reset_without_an_account_says_so_and_keeps_the_token(world: World) -> None:
    path = world.allow_reset()
    assert (await world.reset()).status_code == 409 and path.exists()


@pytest.mark.parametrize("world", [False], indirect=True)
async def test_outside_the_installed_app_none_of_this_exists(world: World) -> None:
    from trading_platform.auth.owner import create_owner

    world.allow_reset()
    assert (await world.create_owner()).status_code == 404
    assert (await world.reset()).status_code == 404
    await create_owner(
        world.factory,
        email="owner@example.com",
        password=OWNER["password"],
        recover=False,
        clock=world.clock,
    )
    assert await world.login() == 200
    body = {"values": {"TIINGO_API_KEY": "abc"}}
    assert (await world.post("/setup/keys/forex", body)).status_code == 404
    assert (await world.post("/system/restart")).status_code == 404
    assert not (world.folder / "settings.env").exists()


async def test_keys_are_write_only_and_need_the_owner_and_csrf(world: World) -> None:
    secret = "tiingo-secret-value"
    body = {"values": {"TIINGO_API_KEY": secret}}
    await world.create_owner()
    assert (await world.client.get(f"{API}/setup/keys")).status_code == 401
    assert (await world.post("/setup/keys/forex", body)).status_code == 401
    await world.login()
    refused = await world.post("/setup/keys/forex", body, **{"X-CSRF-Token": "wrong"})
    assert refused.status_code == 403
    saved = await world.post("/setup/keys/forex", body)
    assert saved.json() == {"restart_required": True}
    listed = await world.client.get(f"{API}/setup/keys")
    items = {i["id"]: i["fields"][0]["configured"] for i in listed.json()["items"]}
    assert items == {"forex": True, "ai_nvidia": False}
    page = (await world.client.get(f"{API}/setup")).json()["items"]
    assert {i["id"]: i["state"] for i in page}["crypto"] == "NOT_BUILT"
    assert {i["id"] for i in page} & {"us_market", "sec_filings"} == set()
    assert ".env" not in str(page) and "SEC" not in str(page)
    bad = await world.post("/setup/keys/forex", {"values": {"TIINGO_API_KEY": secret + "\nX=1"}})
    assert bad.status_code == 422
    assert secret not in saved.text + listed.text + bad.text
    assert (await world.post("/setup/keys/us_market", body)).status_code == 404
    async with world.factory() as session:
        stored = [str(row.metadata_) for row in await session.scalars(select(AuditEvent))]
    assert secret not in " ".join(stored)
    assert (await world.post("/setup/keys/forex/remove")).status_code == 200
    assert secret not in (world.folder / "settings.env").read_text("utf-8")


async def test_a_restart_only_raises_the_flag_the_server_gave(world: World) -> None:
    await world.create_owner()
    assert (await world.post("/system/restart")).status_code == 401
    await world.login()
    assert (await world.post("/system/restart")).status_code == 404  # not under the launcher
    calls: list[tuple[object, ...]] = []
    world.app.state.request_restart = lambda *given: calls.append(given)
    assert (await world.post("/system/restart", {"command": "calc.exe"})).status_code == 202
    assert calls == [()]


async def test_the_installed_app_has_its_pairs_and_nothing_to_load(world: World) -> None:
    from trading_platform.instruments.fx_pairs import PAIRS
    from trading_platform.main import _add_fx_pairs

    await world.create_owner()
    await world.login()

    async def items() -> dict[str, dict[str, Any]]:
        page = (await world.client.get(f"{API}/setup")).json()["items"]
        return {item["id"]: item for item in page}

    assert (await items())["instruments"]["state"] == "NEEDS_ACTION"  # never said without proof
    await _add_fx_pairs(world.app)
    page = await items()
    assert page["instruments"]["state"] == "READY"
    assert page["us_stocks"]["state"] == "NOT_BUILT"
    assert page["us_stocks"]["note"] == "US stocks: not available in this version."
    found = await world.client.get(f"{API}/instruments/search", params={"q": "EUR/USD"})
    assert found.status_code == 200 and "EUR/USD" in found.text and len(PAIRS) == 10
    assert (await world.post("/setup/instruments/refresh")).status_code == 404
    async with world.factory() as session:
        assert await session.scalar(select(func.count()).select_from(Job)) == 0


@pytest.mark.parametrize("world", [False], indirect=True)
async def test_loading_instruments_twice_is_one_job(world: World) -> None:
    from trading_platform.auth.owner import create_owner

    await create_owner(
        world.factory,
        email="owner@example.com",
        password=OWNER["password"],
        recover=False,
        clock=world.clock,
    )
    await world.login()
    first = await world.post("/setup/instruments/refresh")
    second = await world.post("/setup/instruments/refresh")
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["id"] == second.json()["id"]
    async with world.factory() as session:
        jobs = list(await session.scalars(select(Job)))
    assert [(j.job_type, j.status) for j in jobs] == [("instruments.refresh", "queued")]


async def test_the_env_file_of_a_checkout_is_never_written(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.core.config import _REPO_ROOT

    real = _REPO_ROOT / ".env"
    before = real.stat().st_mtime_ns if real.exists() else None
    monkeypatch.setitem(Settings.model_config, "env_file", str(real))
    for named in ("", str(real), str(world.folder / "other.env")):
        monkeypatch.setenv("AGICI_SETTINGS_FILE", named)
        with pytest.raises(RuntimeError, match="AGICI_SETTINGS_FILE"):
            writable_settings_file()
    assert (real.stat().st_mtime_ns if real.exists() else None) == before
