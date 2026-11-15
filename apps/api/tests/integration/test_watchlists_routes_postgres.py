"""``/api/v1/watchlists`` end to end: real app, auth, CSRF and a real PostgreSQL schema,
including cross-user access (IDOR) over HTTP (M3.12.4, M3.12.5, M3.12.10)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.db.models.user import User
from trading_platform.instruments.models import Instrument

COOKIE = "trading_session_dev"
BASE = "http://testserver"


@dataclass
class Env:
    alice: httpx.AsyncClient
    bob: httpx.AsyncClient
    alice_csrf: dict[str, str]
    bob_csrf: dict[str, str]
    instruments: list[uuid.UUID]


@pytest.fixture
async def env(settings_factory, factory: Factory) -> AsyncIterator[Env]:  # type: ignore[no-untyped-def]
    app, repo, _, _ = build_auth_app(
        settings_factory, session_cookie_name=COOKIE, session_cookie_secure=False
    )
    alice_user = next(iter(repo.users.values()))
    bob_user = repo.add_user("bob@example.com")

    async with factory() as session:
        for user in (alice_user, bob_user):
            session.add(
                User(id=user.id, email=user.email, password_hash="x", updated_at=user.updated_at)
            )
        instruments = [
            Instrument(
                instrument_type="EQUITY_COMMON",
                display_symbol=f"S{i}",
                display_name=f"Company {i}",
                lifecycle_status="ACTIVE",
                classification_source="test",
                classification_confidence=1,
            )
            for i in range(3)
        ]
        session.add_all(instruments)
        await session.commit()
        instrument_ids = [i.instrument_id for i in instruments]

    async def _db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    transport = httpx.ASGITransport(app=app)
    alice = httpx.AsyncClient(transport=transport, base_url=BASE)
    bob = httpx.AsyncClient(transport=transport, base_url=BASE)
    headers: dict[str, dict[str, str]] = {}
    for name, client, email in (
        ("alice", alice, "owner@example.com"),
        ("bob", bob, "bob@example.com"),
    ):
        response = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
        )
        assert response.status_code == 200, response.text
        headers[name] = {"X-CSRF-Token": client.cookies["trading_csrf"]}
    try:
        yield Env(alice, bob, headers["alice"], headers["bob"], instrument_ids)
    finally:
        await alice.aclose()
        await bob.aclose()


async def test_authentication_and_csrf_are_required(env: Env) -> None:
    anonymous = httpx.AsyncClient(transport=env.alice._transport, base_url=BASE)  # noqa: SLF001
    try:
        assert (await anonymous.get("/api/v1/watchlists")).status_code == 401
        assert (await anonymous.post("/api/v1/watchlists", json={"name": "x"})).status_code == 401
    finally:
        await anonymous.aclose()
    # signed in but no / forged CSRF token
    assert (await env.alice.post("/api/v1/watchlists", json={"name": "x"})).status_code == 403
    forged = await env.alice.post(
        "/api/v1/watchlists", json={"name": "x"}, headers={"X-CSRF-Token": "forged"}
    )
    assert forged.status_code == 403
    assert (await env.alice.get("/api/v1/watchlists")).json() == {"watchlists": []}


async def test_full_lifecycle_over_http(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    created = await a.post("/api/v1/watchlists", json={"name": "US Market"}, headers=h)
    assert created.status_code == 201
    wl = created.json()
    assert wl["version"] == 1 and wl["item_count"] == 0

    first = await a.post(
        f"/api/v1/watchlists/{wl['watchlist_id']}/items",
        json={"instrument_id": str(env.instruments[0])},
        headers=h,
    )
    assert first.status_code == 201
    assert first.json()["already_present"] is False
    again = await a.post(
        f"/api/v1/watchlists/{wl['watchlist_id']}/items",
        json={"instrument_id": str(env.instruments[0])},
        headers=h,
    )
    assert again.status_code == 200
    assert again.json()["already_present"] is True
    assert again.json()["watchlist_item_id"] == first.json()["watchlist_item_id"]

    detail = (await a.get(f"/api/v1/watchlists/{wl['watchlist_id']}")).json()
    assert detail["version"] == 2 and detail["item_count"] == 1
    assert detail["items"][0]["symbol"] == "S0"

    renamed = await a.patch(
        f"/api/v1/watchlists/{wl['watchlist_id']}",
        json={"name": "Very Important \U0001f680", "expected_version": 2},
        headers=h,
    )
    assert renamed.status_code == 200 and renamed.json()["version"] == 3

    removed = await a.delete(
        f"/api/v1/watchlists/{wl['watchlist_id']}/items/{env.instruments[0]}", headers=h
    )
    assert removed.status_code == 204

    archived = await a.delete(f"/api/v1/watchlists/{wl['watchlist_id']}", headers=h)
    assert archived.status_code == 204
    assert (await a.get("/api/v1/watchlists")).json() == {"watchlists": []}
    assert (await a.get(f"/api/v1/watchlists/{wl['watchlist_id']}")).status_code == 404


async def test_stale_write_returns_409_with_the_dedicated_code(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    wl = (await a.post("/api/v1/watchlists", json={"name": "L"}, headers=h)).json()
    await a.post(
        f"/api/v1/watchlists/{wl['watchlist_id']}/items",
        json={"instrument_id": str(env.instruments[0])},
        headers=h,
    )
    stale = await a.patch(
        f"/api/v1/watchlists/{wl['watchlist_id']}",
        json={"name": "Renamed", "expected_version": 1},
        headers=h,
    )
    assert stale.status_code == 409
    error = stale.json()["error"]
    assert error["code"] == "WATCHLIST_VERSION_CONFLICT"
    assert error["details"] == {"current_version": 2}


async def test_reorder_endpoints(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    one = (await a.post("/api/v1/watchlists", json={"name": "One"}, headers=h)).json()
    two = (await a.post("/api/v1/watchlists", json={"name": "Two"}, headers=h)).json()
    reordered = await a.post(
        "/api/v1/watchlists/reorder",
        json={"watchlist_ids": [two["watchlist_id"], one["watchlist_id"]]},
        headers=h,
    )
    assert [w["name"] for w in reordered.json()["watchlists"]] == ["Two", "One"]

    for instrument in env.instruments:
        await a.post(
            f"/api/v1/watchlists/{one['watchlist_id']}/items",
            json={"instrument_id": str(instrument)},
            headers=h,
        )
    version = (await a.get(f"/api/v1/watchlists/{one['watchlist_id']}")).json()["version"]
    order = [str(i) for i in reversed(env.instruments)]
    items = await a.post(
        f"/api/v1/watchlists/{one['watchlist_id']}/items/reorder",
        json={"instrument_ids": order, "expected_version": version},
        headers=h,
    )
    assert [i["instrument_id"] for i in items.json()["items"]] == order
    bad = await a.post(
        f"/api/v1/watchlists/{one['watchlist_id']}/items/reorder",
        json={"instrument_ids": order[:1], "expected_version": version + 1},
        headers=h,
    )
    assert bad.status_code == 422


async def test_validation_and_error_mapping(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    assert (await a.post("/api/v1/watchlists", json={"name": ""}, headers=h)).status_code == 422
    assert (
        await a.post("/api/v1/watchlists", json={"name": "a" * 101}, headers=h)
    ).status_code == 422
    assert (
        await a.post("/api/v1/watchlists", json={"name": "a\x00b"}, headers=h)
    ).status_code == 422
    assert (
        await a.post("/api/v1/watchlists", json={"name": "x", "surprise": 1}, headers=h)
    ).status_code == 422
    await a.post("/api/v1/watchlists", json={"name": "Forex"}, headers=h)
    duplicate = await a.post("/api/v1/watchlists", json={"name": " forex "}, headers=h)
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "CONFLICT"

    wl = (await a.post("/api/v1/watchlists", json={"name": "Items"}, headers=h)).json()
    unknown = await a.post(
        f"/api/v1/watchlists/{wl['watchlist_id']}/items",
        json={"instrument_id": str(uuid.uuid4())},
        headers=h,
    )
    assert unknown.status_code == 404
    # a raw ticker is not an identity
    ticker = await a.post(
        f"/api/v1/watchlists/{wl['watchlist_id']}/items", json={"symbol": "AAPL"}, headers=h
    )
    assert ticker.status_code == 422
    assert (await a.get("/api/v1/watchlists/not-a-uuid")).status_code == 422


async def test_user_a_cannot_touch_user_bs_watchlist(env: Env) -> None:
    """IDOR: no content disclosed, no mutation (M3.12.10)."""

    bob, bh = env.bob, env.bob_csrf
    secret = (await bob.post("/api/v1/watchlists", json={"name": "Bob secret"}, headers=bh)).json()
    bob_id = secret["watchlist_id"]
    await bob.post(
        f"/api/v1/watchlists/{bob_id}/items",
        json={"instrument_id": str(env.instruments[0])},
        headers=bh,
    )

    a, ah = env.alice, env.alice_csrf
    assert (await a.get("/api/v1/watchlists")).json() == {"watchlists": []}
    attempts = [
        await a.get(f"/api/v1/watchlists/{bob_id}"),
        await a.patch(
            f"/api/v1/watchlists/{bob_id}",
            json={"name": "Hacked", "expected_version": 2},
            headers=ah,
        ),
        await a.delete(f"/api/v1/watchlists/{bob_id}", headers=ah),
        await a.post(
            f"/api/v1/watchlists/{bob_id}/items",
            json={"instrument_id": str(env.instruments[1])},
            headers=ah,
        ),
        await a.delete(f"/api/v1/watchlists/{bob_id}/items/{env.instruments[0]}", headers=ah),
        await a.post(
            f"/api/v1/watchlists/{bob_id}/items/reorder",
            json={"instrument_ids": [str(env.instruments[0])], "expected_version": 2},
            headers=ah,
        ),
    ]
    missing = await a.get(f"/api/v1/watchlists/{uuid.uuid4()}")
    for response in attempts:
        assert response.status_code == 404
        # indistinguishable from a list that does not exist
        assert response.json()["error"]["code"] == missing.json()["error"]["code"]
        assert response.json()["error"]["message"] == missing.json()["error"]["message"]
        assert "Bob secret" not in response.text

    untouched = (await bob.get(f"/api/v1/watchlists/{bob_id}")).json()
    assert untouched["name"] == "Bob secret"
    assert untouched["version"] == 2
    assert [i["symbol"] for i in untouched["items"]] == ["S0"]


async def test_export_and_import_over_http(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    wl = (await a.post("/api/v1/watchlists", json={"name": "Core"}, headers=h)).json()
    for instrument in env.instruments[:2]:
        await a.post(
            f"/api/v1/watchlists/{wl['watchlist_id']}/items",
            json={"instrument_id": str(instrument), "note": "=boom"},
            headers=h,
        )

    exported = await a.get("/api/v1/watchlists/export")
    assert exported.status_code == 200
    document = exported.json()
    assert document["schema_version"] == 1
    assert [i["symbol"] for i in document["watchlists"][0]["items"]] == ["S0", "S1"]

    as_csv = await a.get("/api/v1/watchlists/export", params={"format": "csv"})
    assert as_csv.headers["content-type"].startswith("text/csv")
    assert "attachment" in as_csv.headers["content-disposition"]
    assert "'=boom" in as_csv.text  # formula-injection guard

    # bob imports alice's export: dry run is the default and writes nothing
    bob, bh = env.bob, env.bob_csrf
    dry = await bob.post("/api/v1/watchlists/import", json=document, headers=bh)
    assert dry.status_code == 200
    assert dry.json()["dry_run"] is True
    assert dry.json()["totals"]["would_add"] == 2
    assert (await bob.get("/api/v1/watchlists")).json() == {"watchlists": []}

    applied = await bob.post(
        "/api/v1/watchlists/import", params={"dry_run": "false"}, json=document, headers=bh
    )
    assert applied.json()["dry_run"] is False
    bobs = (await bob.get("/api/v1/watchlists")).json()["watchlists"]
    assert [w["name"] for w in bobs] == ["Core"] and bobs[0]["item_count"] == 2

    # the CSV form imports too (text/csv body), merging into the existing list
    merged = await bob.post(
        "/api/v1/watchlists/import",
        params={"dry_run": "false"},
        content=as_csv.content,
        headers={**bh, "Content-Type": "text/csv"},
    )
    assert merged.json()["totals"]["already_present"] == 2
    assert merged.json()["totals"]["would_add"] == 0


async def test_import_validation_and_csrf(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    assert (await a.post("/api/v1/watchlists/import", json={})).status_code == 403  # no CSRF
    bad = await a.post("/api/v1/watchlists/import", content=b"not json", headers=h)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    wrong_schema = await a.post(
        "/api/v1/watchlists/import", json={"schema_version": 9, "watchlists": []}, headers=h
    )
    assert wrong_schema.status_code == 422
    unreadable = await a.post(
        "/api/v1/watchlists/import",
        content=b"symbol\nAAPL\n",
        headers={**h, "Content-Type": "text/csv"},
    )
    assert unreadable.status_code == 422
    # anonymous export is refused
    anonymous = httpx.AsyncClient(transport=a._transport, base_url=BASE)  # noqa: SLF001
    try:
        assert (await anonymous.get("/api/v1/watchlists/export")).status_code == 401
    finally:
        await anonymous.aclose()


async def test_archived_lists_can_be_listed_and_restored_over_http(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    wl = (await a.post("/api/v1/watchlists", json={"name": "Old idea"}, headers=h)).json()
    await a.post(
        f"/api/v1/watchlists/{wl['watchlist_id']}/items",
        json={"instrument_id": str(env.instruments[0])},
        headers=h,
    )
    await a.delete(f"/api/v1/watchlists/{wl['watchlist_id']}", headers=h)

    archived = (await a.get("/api/v1/watchlists/archived")).json()["watchlists"]
    assert [(w["name"], w["item_count"]) for w in archived] == [("Old idea", 1)]
    assert (await env.bob.get("/api/v1/watchlists/archived")).json() == {"watchlists": []}

    # another user cannot restore it, and restore needs CSRF
    other = await env.bob.post(
        f"/api/v1/watchlists/{wl['watchlist_id']}/restore", headers=env.bob_csrf
    )
    assert other.status_code == 404
    assert (await a.post(f"/api/v1/watchlists/{wl['watchlist_id']}/restore")).status_code == 403

    restored = await a.post(f"/api/v1/watchlists/{wl['watchlist_id']}/restore", headers=h)
    assert restored.status_code == 200 and restored.json()["item_count"] == 1
    assert [w["name"] for w in (await a.get("/api/v1/watchlists")).json()["watchlists"]] == [
        "Old idea"
    ]
    again = await a.post(f"/api/v1/watchlists/{wl['watchlist_id']}/restore", headers=h)
    assert again.status_code == 404  # already active

    # a taken name is a conflict, not an overwrite
    await a.delete(f"/api/v1/watchlists/{wl['watchlist_id']}", headers=h)
    await a.post("/api/v1/watchlists", json={"name": "Old idea"}, headers=h)
    conflict = await a.post(f"/api/v1/watchlists/{wl['watchlist_id']}/restore", headers=h)
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "CONFLICT"


async def test_renaming_to_an_existing_name_over_http_is_a_409_not_a_500(env: Env) -> None:
    a, h = env.alice, env.alice_csrf
    await a.post("/api/v1/watchlists", json={"name": "Alpha"}, headers=h)
    beta = (await a.post("/api/v1/watchlists", json={"name": "Beta"}, headers=h)).json()
    clash = await a.patch(
        f"/api/v1/watchlists/{beta['watchlist_id']}",
        json={"name": "alpha", "expected_version": beta["version"]},
        headers=h,
    )
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "CONFLICT"
    fine = await a.patch(
        f"/api/v1/watchlists/{beta['watchlist_id']}",
        json={"name": "Gamma", "expected_version": beta["version"]},
        headers=h,
    )
    assert fine.status_code == 200 and fine.json()["name"] == "Gamma"
