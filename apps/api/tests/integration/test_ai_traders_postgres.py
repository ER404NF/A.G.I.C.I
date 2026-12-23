"""AI traders over real PostgreSQL and the real HTTP stack: roster, limits and retirement."""

# ruff: noqa: F811 - the imported `env` fixture is re-named by each test that asks for it

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from decimal import Decimal

import httpx
import pytest

from tests.integration.test_demo_trading_postgres import BTC, Env, env  # noqa: F401
from trading_platform.api.routes.local_ai import get_hardware
from trading_platform.execution.domain import OrderRequest, OrderType, Side
from trading_platform.execution.service import PaperService
from trading_platform.local_ai.hardware import Hardware
from trading_platform.traders.service import TraderConflict, TraderService

MODEL = "qwen3:8b"


def _machine(vram: float = 8, ram: float = 8) -> Hardware:
    return Hardware(
        ram_gb=ram,
        cpu_name="test",
        cpu_cores=8,
        gpu_name="test card",
        vram_gb=vram,
        unified_memory=False,
        disk_free_gb=100,
        models_dir="x",
    )


@pytest.fixture
def small(env: Env) -> Iterator[Env]:
    """The father's computer: 8 GB of memory and 8 GB of graphics memory, so two AI traders."""

    app = env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.dependency_overrides[get_hardware] = _machine
    yield env
    app.dependency_overrides.pop(get_hardware, None)


async def _wallet(env: Env, name: str = "W") -> str:
    made = await env.post("/wallets", {"name": name, "balance": "1000"})
    assert made.status_code == 201, made.text
    return str(made.json()["wallet_id"])


async def _create(env: Env, wallet: str, name: str = "Alpha", **extra: object) -> httpx.Response:
    return await env.client.post(
        "/api/v1/ai-traders",
        json={"name": name, "wallet_id": wallet, "model_tag": MODEL, **extra},
        headers=env.csrf,
    )


async def _trader(env: Env, wallet: str, name: str = "Alpha") -> str:
    made = await _create(env, wallet, name)
    assert made.status_code == 201, made.text
    return str(made.json()["trader_id"])


async def _names(env: Env, path: str = "") -> list[str]:
    response = await env.client.get(f"/api/v1/ai-traders{path}")
    assert response.status_code == 200, response.text
    return [t["name"] for t in response.json()["traders"]]


async def test_a_trader_is_made_for_one_wallet_and_listed_with_the_limit(small: Env) -> None:
    wallet = await _wallet(small, "Practice")
    made = await _create(small, wallet, "Alpha", playbook="Be careful.")
    assert made.status_code == 201, made.text
    body = made.json()
    assert (body["wallet_name"], body["status"], body["model_name"]) == (
        "Practice",
        "ACTIVE",
        "Qwen 3 8B",
    )
    listing = (await small.client.get("/api/v1/ai-traders")).json()
    assert (listing["limit"], listing["live"]) == (2, 1)


async def test_the_model_must_be_on_the_apps_list_and_the_wallet_must_be_yours(small: Env) -> None:
    wallet = await _wallet(small)
    assert (await _create(small, wallet, model_tag="made-up:1b")).status_code == 422
    other = str(uuid.uuid4())
    assert (await _create(small, other)).status_code == 404


async def test_one_live_trader_per_wallet_and_the_computers_limit(small: Env) -> None:
    a, b, c = await _wallet(small, "A"), await _wallet(small, "B"), await _wallet(small, "C")
    await _trader(small, a, "One")
    assert (await _create(small, a, "Again")).status_code == 409
    await _trader(small, b, "Two")
    over = await _create(small, c, "Three")
    assert over.status_code == 409 and "2 AI traders" in over.json()["error"]["message"]


async def test_a_stronger_computer_allows_more(env: Env) -> None:
    app = env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.dependency_overrides[get_hardware] = lambda: _machine(vram=24, ram=64)
    try:
        for index in range(5):
            await _trader(env, await _wallet(env, f"W{index}"), f"T{index}")
        assert (await env.client.get("/api/v1/ai-traders")).json()["limit"] >= 5
    finally:
        app.dependency_overrides.pop(get_hardware, None)


async def test_an_archived_wallet_cannot_get_a_trader(small: Env) -> None:
    wallet = await _wallet(small)
    await small.post(f"/wallets/{wallet}/archive", {})
    assert (await _create(small, wallet)).status_code == 409


async def test_edit_pause_and_reorder(small: Env) -> None:
    a, b = await _wallet(small, "A"), await _wallet(small, "B")
    first, second = await _trader(small, a, "One"), await _trader(small, b, "Two")
    edited = await small.client.patch(
        f"/api/v1/ai-traders/{first}",
        json={"name": "Renamed", "playbook": "Trade less."},
        headers=small.csrf,
    )
    assert edited.status_code == 200 and edited.json()["name"] == "Renamed"
    paused = await small.client.put(
        f"/api/v1/ai-traders/{first}/paused", json={"paused": True}, headers=small.csrf
    )
    assert paused.json()["status"] == "PAUSED"
    moved = await small.client.post(
        "/api/v1/ai-traders/reorder", json={"trader_ids": [second, first]}, headers=small.csrf
    )
    assert [t["name"] for t in moved.json()["traders"]] == ["Two", "Renamed"]
    bad = await small.client.post(
        "/api/v1/ai-traders/reorder", json={"trader_ids": [first]}, headers=small.csrf
    )
    assert bad.status_code == 422


async def test_retiring_needs_a_flat_wallet_then_keeps_everything(small: Env) -> None:
    wallet = await small.wallet()
    trader = await _trader(small, wallet, "Alpha")
    await small.quote("100", "101")
    assert (await small.order(wallet, quantity="1"))["status"] == "FILLED"

    review = (await small.client.get(f"/api/v1/ai-traders/{trader}/retirement-review")).json()
    assert review["can_retire"] is False and review["history"]["open_positions"] == 1
    body = {"lessons": "Sized too big.", "playbook": "Risk 1% a trade."}
    blocked = await small.client.post(
        f"/api/v1/ai-traders/{trader}/retire", json=body, headers=small.csrf
    )
    assert blocked.status_code == 409

    assert (await small.order(wallet, quantity="1", side="SELL"))["status"] == "FILLED"
    review = (await small.client.get(f"/api/v1/ai-traders/{trader}/retirement-review")).json()
    assert review["can_retire"] is True
    assert (review["history"]["orders"], review["history"]["filled"]) == (2, 2)

    done = await small.client.post(
        f"/api/v1/ai-traders/{trader}/retire", json=body, headers=small.csrf
    )
    assert done.status_code == 200, done.text
    record = done.json()
    assert record["trader"]["status"] == "RETIRED" and record["lessons"] == "Sized too big."
    assert record["playbook_before"] == "" and record["playbook_after"] == "Risk 1% a trade."
    assert record["history"]["orders"] == 2

    # nothing deleted: the record, the wallet and its orders are all still there, wallet halted
    assert await _names(small) == []
    assert await _names(small, "/retired") == ["Alpha"]
    again = (await small.client.get(f"/api/v1/ai-traders/{trader}/retirement")).json()
    assert again["history"] == record["history"]
    detail = await small.detail(wallet)
    assert detail["halted"] is True and len(detail["orders"]) == 2  # type: ignore[arg-type]
    # the retired trader cannot be edited, retired twice or reviewed again
    assert (
        await small.client.patch(
            f"/api/v1/ai-traders/{trader}", json={"name": "x"}, headers=small.csrf
        )
    ).status_code == 409
    assert (
        await small.client.post(
            f"/api/v1/ai-traders/{trader}/retire", json=body, headers=small.csrf
        )
    ).status_code == 409
    # and its wallet can host a new trader
    assert (await _create(small, wallet, "Beta")).status_code == 201


async def test_retiring_needs_the_lessons_written_down(small: Env) -> None:
    trader = await _trader(small, await _wallet(small))
    for body in ({"lessons": "   ", "playbook": ""}, {"lessons": "", "playbook": ""}):
        refused = await small.client.post(
            f"/api/v1/ai-traders/{trader}/retire", json=body, headers=small.csrf
        )
        assert refused.status_code == 422, body


async def test_the_routes_need_the_owner_and_csrf(small: Env) -> None:
    anonymous = httpx.AsyncClient(
        transport=small.client._transport,  # noqa: SLF001
        base_url="http://testserver",
    )
    assert (await anonymous.get("/api/v1/ai-traders")).status_code == 401
    await anonymous.aclose()
    wallet = await _wallet(small)
    refused = await small.client.post(
        "/api/v1/ai-traders", json={"name": "x", "wallet_id": wallet, "model_tag": MODEL}
    )
    assert refused.status_code == 403


async def test_agent_status_reports_limits_use_and_no_browser_engine(small: Env) -> None:
    await _trader(small, await _wallet(small))
    body = (await small.client.get("/api/v1/agent/status")).json()
    assert body["chats"] == {"limit": 3, "in_use": 0}
    assert body["traders"] == {"limit": 2, "in_use": 1}
    assert body["browsers"] == {"limit": 1, "in_use": 0, "engine": None, "connected": False}
    anonymous = httpx.AsyncClient(
        transport=small.client._transport,  # noqa: SLF001
        base_url="http://testserver",
    )
    assert (await anonymous.get("/api/v1/agent/status")).status_code == 401
    await anonymous.aclose()


async def test_retiring_sees_an_order_that_was_being_filled_at_the_same_moment(small: Env) -> None:
    wallet = await small.wallet()
    trader = uuid.UUID(await _trader(small, wallet))
    await small.quote("99", "100")
    async with small.factory() as trading, small.factory() as retiring:
        await PaperService(trading).place_order(
            small.owner,
            uuid.UUID(wallet),
            BTC,
            OrderRequest(Side.BUY, OrderType.MARKET, Decimal(1)),
            client_order_id="last-moment",
            now=small.clock.now(),
        )
        service = TraderService(retiring)
        row = await service.trader(small.owner, trader, lock=True)
        task = asyncio.create_task(
            service.retire(row, lessons="done", playbook="", now=small.clock.now())
        )
        await asyncio.sleep(0.2)
        await trading.commit()
        with pytest.raises(TraderConflict, match="positions"):
            await task
