"""Wallet tabs: rename, reorder, archive and restore (nothing is ever deleted)."""

# ruff: noqa: F811 - the imported `env` fixture is re-named by each test that asks for it

from __future__ import annotations

from tests.integration.test_demo_trading_postgres import BTC, Env, env  # noqa: F401


async def _names(env: Env, path: str = "/wallets") -> list[str]:
    response = await env.client.get(f"/api/v1/demo{path}")
    assert response.status_code == 200, response.text
    return [w["name"] for w in response.json()["wallets"]]


async def _make(env: Env, name: str) -> str:
    made = await env.post("/wallets", {"name": name, "balance": "1000"})
    assert made.status_code == 201, made.text
    return str(made.json()["wallet_id"])


async def test_new_wallets_go_to_the_end_of_the_tabs(env: Env) -> None:
    await _make(env, "A")
    await _make(env, "B")
    await _make(env, "C")
    assert await _names(env) == ["A", "B", "C"]


async def test_a_wallet_can_be_renamed(env: Env) -> None:
    wallet = await _make(env, "Old")
    renamed = await env.client.patch(
        f"/api/v1/demo/wallets/{wallet}", json={"name": "  New name "}, headers=env.csrf
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "New name"
    blank = await env.client.patch(
        f"/api/v1/demo/wallets/{wallet}", json={"name": "   "}, headers=env.csrf
    )
    assert blank.status_code == 422


async def test_the_tab_order_can_be_changed_only_with_every_open_wallet(env: Env) -> None:
    a, b, c = await _make(env, "A"), await _make(env, "B"), await _make(env, "C")
    moved = await env.post("/wallets/reorder", {"wallet_ids": [c, a, b]})
    assert moved.status_code == 200, moved.text
    assert [w["name"] for w in moved.json()["wallets"]] == ["C", "A", "B"]
    assert await _names(env) == ["C", "A", "B"]
    for bad in ([a, b], [a, a, b, c], [a, b, c, "00000000-0000-0000-0000-000000000001"]):
        refused = await env.post("/wallets/reorder", {"wallet_ids": bad})
        assert refused.status_code == 422, bad


async def test_an_archived_wallet_leaves_the_tabs_and_comes_back_at_the_end(env: Env) -> None:
    a, b = await _make(env, "A"), await _make(env, "B")
    done = await env.post(f"/wallets/{a}/archive", {})
    assert done.status_code == 200 and done.json()["archived"] is True
    assert await _names(env) == ["B"]
    assert await _names(env, "/wallets/archived") == ["A"]
    # still readable, and its money is untouched
    assert (await env.detail(a))["balance"] == "1000.00"
    back = await env.post(f"/wallets/{a}/restore", {})
    assert back.status_code == 200 and back.json()["archived"] is False
    assert await _names(env) == ["B", "A"]
    assert b


async def test_an_archived_wallet_cannot_trade(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("100", "101")
    await env.post(f"/wallets/{wallet}/archive", {})
    sent = await env.post(
        f"/wallets/{wallet}/orders",
        {
            "instrument_id": str(BTC),
            "side": "BUY",
            "quantity": "1",
            "client_order_id": "abcdefgh1",
        },
    )
    assert sent.status_code == 409, sent.text


async def test_a_wallet_with_a_position_or_working_order_cannot_be_archived(env: Env) -> None:
    wallet = await env.wallet()
    await env.quote("100", "101")
    filled = await env.order(wallet, quantity="1")
    assert filled["status"] == "FILLED"
    refused = await env.post(f"/wallets/{wallet}/archive", {})
    assert refused.status_code == 409, refused.text
    assert await _names(env) == ["Practice"]
    # close it, then it can be archived
    closed = await env.order(wallet, quantity="1", side="SELL")
    assert closed["status"] == "FILLED"
    assert (await env.post(f"/wallets/{wallet}/archive", {})).status_code == 200


async def test_the_new_routes_need_csrf_and_a_known_wallet(env: Env) -> None:
    wallet = await _make(env, "A")
    assert (await env.client.post(f"/api/v1/demo/wallets/{wallet}/archive")).status_code == 403
    missing = await env.post("/wallets/00000000-0000-0000-0000-000000000009/archive", {})
    assert missing.status_code == 404
