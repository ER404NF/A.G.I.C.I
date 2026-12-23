"""Watchlist sections and market notes over real PostgreSQL and the real HTTP stack."""

# ruff: noqa: F811 - the imported `env` fixture is re-named by each test that asks for it

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx

from tests.integration.conftest import Factory
from tests.integration.test_watchlists_routes_postgres import BASE, Env, env  # noqa: F401
from trading_platform.watchlists.sections import NoteService, SectionError

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


async def _list(env: Env, items: int = 3) -> str:
    made = await env.alice.post("/api/v1/watchlists", json={"name": "Main"}, headers=env.alice_csrf)
    assert made.status_code == 201, made.text
    watchlist = str(made.json()["watchlist_id"])
    for instrument in env.instruments[:items]:
        added = await env.alice.post(
            f"/api/v1/watchlists/{watchlist}/items",
            json={"instrument_id": str(instrument)},
            headers=env.alice_csrf,
        )
        assert added.status_code == 201, added.text
    return watchlist


async def _section(env: Env, watchlist: str, name: str) -> httpx.Response:
    return await env.alice.post(
        f"/api/v1/watchlists/{watchlist}/sections", json={"name": name}, headers=env.alice_csrf
    )


async def _layout(env: Env, watchlist: str) -> dict:  # type: ignore[type-arg]
    response = await env.alice.get(f"/api/v1/watchlists/{watchlist}/sections")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def test_instruments_are_grouped_into_sections_and_nothing_else_changes(env: Env) -> None:
    watchlist = await _list(env)
    version = (await env.alice.get(f"/api/v1/watchlists/{watchlist}")).json()["version"]
    crypto = (await _section(env, watchlist, "  Crypto ")).json()["sections"][0]["section_id"]
    forex = (await _section(env, watchlist, "Forex")).json()["sections"][1]["section_id"]
    assert [s["name"] for s in (await _layout(env, watchlist))["sections"]] == ["Crypto", "Forex"]

    a, b, c = (str(i) for i in env.instruments)
    for instrument, section in ((a, crypto), (c, forex)):
        done = await env.alice.put(
            f"/api/v1/watchlists/{watchlist}/sections/assign",
            json={"instrument_id": instrument, "section_id": section},
            headers=env.alice_csrf,
        )
        assert done.status_code == 200, done.text
    layout = await _layout(env, watchlist)
    assert layout["sections"][0]["instrument_ids"] == [a]
    assert layout["sections"][1]["instrument_ids"] == [c]
    assert layout["unsectioned_instrument_ids"] == [b]

    # the watchlist itself is untouched: same items, same order, same version
    detail = (await env.alice.get(f"/api/v1/watchlists/{watchlist}")).json()
    assert [i["instrument_id"] for i in detail["items"]] == [a, b, c]
    assert detail["version"] == version

    back = await env.alice.put(
        f"/api/v1/watchlists/{watchlist}/sections/assign",
        json={"instrument_id": a, "section_id": None},
        headers=env.alice_csrf,
    )
    assert back.json()["unsectioned_instrument_ids"] == [a, b]


async def test_a_section_name_must_be_new_and_the_right_size(env: Env) -> None:
    watchlist = await _list(env, 1)
    assert (await _section(env, watchlist, "Crypto")).status_code == 201
    assert (await _section(env, watchlist, "crypto")).status_code == 409
    assert (await _section(env, watchlist, "  CRYPTO  ")).status_code == 409
    assert (await _section(env, watchlist, "x" * 61)).status_code == 422
    assert (await _section(env, watchlist, "   ")).status_code == 422


async def test_rename_reorder_and_the_limit(env: Env) -> None:
    watchlist = await _list(env, 1)
    first = (await _section(env, watchlist, "One")).json()["sections"][0]["section_id"]
    second = (await _section(env, watchlist, "Two")).json()["sections"][1]["section_id"]
    renamed = await env.alice.patch(
        f"/api/v1/watchlists/{watchlist}/sections/{first}",
        json={"name": "Uno"},
        headers=env.alice_csrf,
    )
    assert renamed.status_code == 200
    clash = await env.alice.patch(
        f"/api/v1/watchlists/{watchlist}/sections/{second}",
        json={"name": "uno"},
        headers=env.alice_csrf,
    )
    assert clash.status_code == 409
    moved = await env.alice.post(
        f"/api/v1/watchlists/{watchlist}/sections/reorder",
        json={"section_ids": [second, first]},
        headers=env.alice_csrf,
    )
    assert [s["name"] for s in moved.json()["sections"]] == ["Two", "Uno"]
    bad = await env.alice.post(
        f"/api/v1/watchlists/{watchlist}/sections/reorder",
        json={"section_ids": [first]},
        headers=env.alice_csrf,
    )
    assert bad.status_code == 422
    for index in range(18):
        assert (await _section(env, watchlist, f"S{index}")).status_code == 201
    assert (await _section(env, watchlist, "one too many")).status_code == 409


async def test_deleting_a_section_keeps_its_instruments(env: Env) -> None:
    watchlist = await _list(env)
    section = (await _section(env, watchlist, "Crypto")).json()["sections"][0]["section_id"]
    for instrument in env.instruments[:2]:
        await env.alice.put(
            f"/api/v1/watchlists/{watchlist}/sections/assign",
            json={"instrument_id": str(instrument), "section_id": section},
            headers=env.alice_csrf,
        )
    gone = await env.alice.delete(
        f"/api/v1/watchlists/{watchlist}/sections/{section}", headers=env.alice_csrf
    )
    assert gone.status_code == 200 and gone.json()["sections"] == []
    assert len(gone.json()["unsectioned_instrument_ids"]) == 3
    detail = (await env.alice.get(f"/api/v1/watchlists/{watchlist}")).json()
    assert len(detail["items"]) == 3


async def test_assigning_needs_a_real_section_and_an_instrument_in_the_list(env: Env) -> None:
    watchlist = await _list(env, 1)
    section = (await _section(env, watchlist, "Crypto")).json()["sections"][0]["section_id"]
    other = str(env.instruments[2])  # exists, but is not in this watchlist
    for body in (
        {"instrument_id": other, "section_id": section},
        {"instrument_id": str(env.instruments[0]), "section_id": str(uuid.uuid4())},
    ):
        refused = await env.alice.put(
            f"/api/v1/watchlists/{watchlist}/sections/assign", json=body, headers=env.alice_csrf
        )
        assert refused.status_code == 404, body


async def test_other_users_cannot_see_or_change_sections_and_csrf_is_needed(env: Env) -> None:
    watchlist = await _list(env, 1)
    section = (await _section(env, watchlist, "Crypto")).json()["sections"][0]["section_id"]
    url = f"/api/v1/watchlists/{watchlist}/sections"
    assert (await env.bob.get(url)).status_code == 404
    assert (await env.bob.post(url, json={"name": "x"}, headers=env.bob_csrf)).status_code == 404
    assert (await env.bob.delete(f"{url}/{section}", headers=env.bob_csrf)).status_code == 404
    assert (await env.alice.post(url, json={"name": "x"})).status_code == 403
    anonymous = httpx.AsyncClient(transport=env.alice._transport, base_url=BASE)  # noqa: SLF001
    assert (await anonymous.get(url)).status_code == 401
    await anonymous.aclose()


async def test_notes_can_be_written_hidden_and_brought_back(env: Env) -> None:
    csrf = env.alice_csrf
    made = await env.alice.post(
        "/api/v1/market-notes",
        json={
            "text": "  Watching the Fed on Wednesday. ",
            "instrument_id": str(env.instruments[0]),
        },
        headers=csrf,
    )
    assert made.status_code == 201, made.text
    note = made.json()
    assert (note["source"], note["text"], note["dismissed"]) == (
        "OWNER",
        "Watching the Fed on Wednesday.",
        False,
    )
    listed = (await env.alice.get("/api/v1/market-notes")).json()["notes"]
    assert [n["note_id"] for n in listed] == [note["note_id"]]

    hidden = await env.alice.put(
        f"/api/v1/market-notes/{note['note_id']}/dismissed", json={"dismissed": True}, headers=csrf
    )
    assert hidden.json()["dismissed"] is True
    assert (await env.alice.get("/api/v1/market-notes")).json()["notes"] == []
    shown = (await env.alice.get("/api/v1/market-notes?dismissed=true")).json()["notes"]
    assert [n["note_id"] for n in shown] == [note["note_id"]]  # nothing was deleted
    back = await env.alice.put(
        f"/api/v1/market-notes/{note['note_id']}/dismissed", json={"dismissed": False}, headers=csrf
    )
    assert back.json()["dismissed"] is False


async def test_note_rules_ownership_and_csrf(env: Env) -> None:
    csrf = env.alice_csrf
    assert (
        await env.alice.post("/api/v1/market-notes", json={"text": "x" * 2001}, headers=csrf)
    ).status_code == 422
    assert (
        await env.alice.post("/api/v1/market-notes", json={"text": "   "}, headers=csrf)
    ).status_code == 422
    unknown = await env.alice.post(
        "/api/v1/market-notes",
        json={"text": "hi", "instrument_id": str(uuid.uuid4())},
        headers=csrf,
    )
    assert unknown.status_code == 404
    assert (await env.alice.post("/api/v1/market-notes", json={"text": "hi"})).status_code == 403
    mine = (
        await env.alice.post("/api/v1/market-notes", json={"text": "mine"}, headers=csrf)
    ).json()
    assert (await env.bob.get("/api/v1/market-notes")).json()["notes"] == []
    stolen = await env.bob.put(
        f"/api/v1/market-notes/{mine['note_id']}/dismissed",
        json={"dismissed": True},
        headers=env.bob_csrf,
    )
    assert stolen.status_code == 404


async def test_an_agent_note_must_cite_a_real_article(env: Env, factory: Factory) -> None:
    owner = next(iter((await env.alice.get("/api/v1/auth/me"),))).json()["id"]
    async with factory() as session:
        service = NoteService(session)
        try:
            await service.add_agent_note(
                uuid.UUID(owner), "Rates held.", news_id=uuid.uuid4(), instrument_id=None, now=NOW
            )
        except SectionError as exc:
            assert "unknown news article" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("an agent note citing nothing real must be refused")
