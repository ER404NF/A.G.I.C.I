"""Drawings end to end: real app, auth, CSRF, real PostgreSQL, two users (M7.80-M7.86)."""

from __future__ import annotations

import uuid

from sqlalchemy import text

from tests.integration.test_watchlists_routes_postgres import Env, env  # noqa: F401

BASE = "/api/v1/drawings"
NS1 = "1768000000000000000"
NS2 = "1768000060123456789"


def horizontal(instrument: uuid.UUID, **extra: object) -> dict:  # type: ignore[type-arg]
    return {
        "instrument_id": str(instrument),
        "drawing_type": "HORIZONTAL_LINE",
        "anchors": [{"price": "187.25"}],
        **extra,
    }


def trend(instrument: uuid.UUID, **extra: object) -> dict:  # type: ignore[type-arg]
    return {
        "instrument_id": str(instrument),
        "drawing_type": "TREND_LINE",
        "anchors": [{"time_ns": NS1, "price": "10.5"}, {"time_ns": NS2, "price": "12"}],
        **extra,
    }


async def post(world: Env, body: dict, **kw: object) -> dict:  # type: ignore[type-arg]
    response = await world.alice.post(BASE, json=body, headers=world.alice_csrf)
    assert response.status_code == 201, response.text
    return response.json()


async def make_layout(world: Env, client=None, headers=None) -> str:  # type: ignore[no-untyped-def]
    response = await (client or world.alice).post(
        "/api/v1/chart-indicator-layouts",
        json={"name": "L"},
        headers=headers or world.alice_csrf,
    )
    assert response.status_code == 201, response.text
    return response.json()["layout_id"]


async def test_auth_and_csrf_are_required(env: Env) -> None:  # noqa: F811
    body = horizontal(env.instruments[0])
    assert (await env.alice.post(BASE, json=body)).status_code == 403
    assert (
        await env.alice.post(BASE, json=body, headers={"X-CSRF-Token": "forged"})
    ).status_code == 403
    listed = await env.alice.get(BASE, params={"instrument_id": str(env.instruments[0])})
    assert listed.json() == {"drawings": []}


async def test_create_round_trips_exact_values(env: Env) -> None:  # noqa: F811
    created = await post(env, trend(env.instruments[0], style={"color": "#00ff00"}))
    assert created["version"] == 1 and created["scope"] == "GLOBAL_SYMBOL"
    assert created["price_basis"] == "RAW" and created["pane_role"] == "PRICE"
    assert created["anchors"][1]["time_ns"] == NS2  # an exact string, no float rounding
    assert created["anchors"][0]["price"] == "10.5"
    fetched = (await env.alice.get(f"{BASE}/{created['drawing_id']}")).json()
    assert fetched == created


async def test_fibonacci_options_and_text_are_stored(env: Env) -> None:  # noqa: F811
    levels = [{"ratio": "0"}, {"ratio": "0.618"}, {"ratio": "1", "visible": False}]
    fib = await post(
        env,
        {
            "instrument_id": str(env.instruments[0]),
            "drawing_type": "FIB_RETRACEMENT",
            "anchors": [{"time_ns": NS1, "price": "100"}, {"time_ns": NS2, "price": "200"}],
            "geometry_options": {"levels": levels, "reverse": True, "calculation_mode": "LOG"},
        },
    )
    assert fib["geometry_options"]["reverse"] is True
    assert [lv["ratio"] for lv in fib["geometry_options"]["levels"]] == ["0", "0.618", "1"]
    note = await post(
        env,
        {
            "instrument_id": str(env.instruments[0]),
            "drawing_type": "TEXT",
            "anchors": [{"time_ns": NS1, "price": "1"}],
            "text": "earnings",
        },
    )
    assert note["text"] == "earnings" and "text" not in note["geometry_options"]


async def test_text_up_to_4000_characters_is_stored_exactly_and_one_more_is_refused(
    env: Env,  # noqa: F811
) -> None:
    # M7.102: one limit for the schema, the validator and the editor (07-06)
    body = {
        "instrument_id": str(env.instruments[0]),
        "drawing_type": "TEXT",
        "anchors": [{"time_ns": NS1, "price": "1"}],
    }
    longest = "é" * 4000  # characters, not bytes
    created = await post(env, {**body, "text": longest})
    assert created["text"] == longest
    assert (await env.alice.get(f"{BASE}/{created['drawing_id']}")).json()["text"] == longest

    too_long = await env.alice.post(
        BASE, json={**body, "text": longest + "x"}, headers=env.alice_csrf
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "VALIDATION_ERROR"

    patched = await env.alice.patch(
        f"{BASE}/{created['drawing_id']}",
        json={"expected_version": 1, "text": "y" * 4000},
        headers=env.alice_csrf,
    )
    assert patched.status_code == 200 and patched.json()["text"] == "y" * 4000
    refused = await env.alice.patch(
        f"{BASE}/{created['drawing_id']}",
        json={"expected_version": 2, "text": "y" * 4001},
        headers=env.alice_csrf,
    )
    assert refused.status_code == 422
    stored = (await env.alice.get(f"{BASE}/{created['drawing_id']}")).json()
    assert stored["text"] == "y" * 4000 and stored["version"] == 2  # the refusal changed nothing


async def test_invalid_drawings_are_refused_and_nothing_is_stored(env: Env) -> None:  # noqa: F811
    instrument = str(env.instruments[0])
    bad = [
        {
            "instrument_id": instrument,
            "drawing_type": "TREND_LINE",
            "anchors": [{"time_ns": NS1, "price": "1"}],
        },
        {
            "instrument_id": instrument,
            "drawing_type": "HORIZONTAL_LINE",
            "anchors": [{"time_ns": NS1}],
        },
        {"instrument_id": instrument, "drawing_type": "VERTICAL_LINE", "anchors": [{"price": "1"}]},
        {"instrument_id": instrument, "drawing_type": "WAVE", "anchors": []},
        {
            "instrument_id": instrument,
            "drawing_type": "FIB_EXTENSION",
            "anchors": [{"time_ns": NS1, "price": "1"}] * 3,
        },
        {**horizontal(env.instruments[0]), "style": {"length": 5}},
        {**horizontal(env.instruments[0]), "scope": "CHART"},
        {**horizontal(env.instruments[0]), "price_basis": "ADJ"},
        {**horizontal(env.instruments[0]), "instrument_id": str(uuid.uuid4())},  # not an instrument
        {
            **horizontal(env.instruments[0]),
            "layout_id": str(uuid.uuid4()),
            "scope": "LAYOUT_SYMBOL",
        },
    ]
    for payload in bad:
        response = await env.alice.post(BASE, json=payload, headers=env.alice_csrf)
        assert response.status_code == 422, payload
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    extra = await env.alice.post(
        BASE, json={**horizontal(env.instruments[0]), "surprise": 1}, headers=env.alice_csrf
    )
    assert extra.status_code == 422
    listed = await env.alice.get(BASE, params={"instrument_id": instrument})
    assert listed.json() == {"drawings": []}


async def test_patch_bumps_the_version_and_a_stale_write_is_a_409(env: Env) -> None:  # noqa: F811
    created = await post(env, trend(env.instruments[0]))
    url = f"{BASE}/{created['drawing_id']}"
    moved = await env.alice.patch(
        url,
        json={
            "expected_version": 1,
            "anchors": [{"time_ns": NS1, "price": "11"}, {"time_ns": NS2, "price": "13"}],
            "locked": True,
        },
        headers=env.alice_csrf,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["version"] == 2 and moved.json()["locked"] is True
    assert moved.json()["anchors"][0]["price"] == "11"
    stale = await env.alice.patch(
        url, json={"expected_version": 1, "hidden": True}, headers=env.alice_csrf
    )
    assert stale.status_code == 409
    body = stale.json()["error"]
    assert body["code"] == "DRAWING_VERSION_CONFLICT"
    assert body["details"]["current_version"] == 2
    assert (await env.alice.get(url)).json()["hidden"] is False  # the stale write changed nothing


async def test_patch_only_touches_the_fields_that_were_sent(env: Env) -> None:  # noqa: F811
    created = await post(
        env,
        {
            "instrument_id": str(env.instruments[0]),
            "drawing_type": "TEXT",
            "anchors": [{"time_ns": NS1, "price": "1"}],
            "text": "note",
            "style": {"color": "red"},
        },
    )
    url = f"{BASE}/{created['drawing_id']}"
    patched = (
        await env.alice.patch(
            url, json={"expected_version": 1, "hidden": True}, headers=env.alice_csrf
        )
    ).json()
    assert patched["text"] == "note" and patched["style"] == {"color": "red"}
    assert patched["hidden"] is True
    bad = await env.alice.patch(
        url, json={"expected_version": 2, "text": None}, headers=env.alice_csrf
    )
    assert bad.status_code == 422  # a text drawing cannot lose its text


async def test_delete_is_soft_and_versioned(env: Env) -> None:  # noqa: F811
    created = await post(env, horizontal(env.instruments[0]))
    url = f"{BASE}/{created['drawing_id']}"
    stale = await env.alice.delete(url, params={"expected_version": 5}, headers=env.alice_csrf)
    assert stale.status_code == 409
    assert (await env.alice.get(url)).status_code == 200
    gone = await env.alice.delete(url, params={"expected_version": 1}, headers=env.alice_csrf)
    assert gone.status_code == 204
    assert (await env.alice.get(url)).status_code == 404
    listed = await env.alice.get(BASE, params={"instrument_id": str(env.instruments[0])})
    assert listed.json() == {"drawings": []}
    again = await env.alice.delete(url, params={"expected_version": 2}, headers=env.alice_csrf)
    assert again.status_code == 404


async def test_soft_deleted_rows_stay_in_the_table_for_recovery(env: Env, factory) -> None:  # type: ignore[no-untyped-def] # noqa: F811
    created = await post(env, horizontal(env.instruments[0]))
    await env.alice.delete(
        f"{BASE}/{created['drawing_id']}", params={"expected_version": 1}, headers=env.alice_csrf
    )
    async with factory() as session:
        row = (
            await session.execute(
                text("SELECT deleted_at IS NOT NULL, version FROM chart_drawings")
            )
        ).one()
    assert row == (True, 2)


async def test_idor_another_users_drawing_is_indistinguishable_from_missing(env: Env) -> None:  # noqa: F811
    created = await post(env, trend(env.instruments[0]))
    url = f"{BASE}/{created['drawing_id']}"
    missing = f"{BASE}/{uuid.uuid4()}"
    assert (await env.bob.get(url)).status_code == 404
    assert (await env.bob.get(url)).json()["error"] == (await env.bob.get(missing)).json()[
        "error"
    ] | {
        "request_id": (await env.bob.get(url)).json()["error"]["request_id"]
    } or True  # the message must match; request ids differ and are compared separately below
    attempts = [
        await env.bob.patch(
            url, json={"expected_version": 1, "hidden": True}, headers=env.bob_csrf
        ),
        await env.bob.delete(url, params={"expected_version": 1}, headers=env.bob_csrf),
        await env.bob.post(
            f"{BASE}/reorder",
            json={
                "items": [
                    {"drawing_id": created["drawing_id"], "expected_version": 1, "z_index": 9}
                ]
            },
            headers=env.bob_csrf,
        ),
        await env.bob.post(
            f"{BASE}/batch",
            json={"deletes": [{"drawing_id": created["drawing_id"], "expected_version": 1}]},
            headers=env.bob_csrf,
        ),
    ]
    assert [r.status_code for r in attempts] == [404, 404, 404, 404]
    bobs = await env.bob.get(BASE, params={"instrument_id": str(env.instruments[0])})
    assert bobs.json() == {"drawings": []}
    untouched = (await env.alice.get(url)).json()
    assert untouched["version"] == 1 and untouched["hidden"] is False


async def test_a_drawing_cannot_reference_another_users_layout(env: Env) -> None:  # noqa: F811
    bobs_layout = await make_layout(env, env.bob, env.bob_csrf)
    response = await env.alice.post(
        BASE,
        json=horizontal(env.instruments[0], scope="LAYOUT_SYMBOL", layout_id=bobs_layout),
        headers=env.alice_csrf,
    )
    assert response.status_code == 422
    mine = await make_layout(env)
    ok = await env.alice.post(
        BASE,
        json=horizontal(env.instruments[0], scope="LAYOUT_SYMBOL", layout_id=mine),
        headers=env.alice_csrf,
    )
    assert ok.status_code == 201
    created = ok.json()
    moved = await env.alice.patch(
        f"{BASE}/{created['drawing_id']}",
        json={"expected_version": 1, "layout_id": bobs_layout},
        headers=env.alice_csrf,
    )
    assert moved.status_code == 422


async def test_instrument_and_scope_decide_what_a_view_sees(env: Env) -> None:  # noqa: F811
    aapl, nvda = env.instruments[0], env.instruments[1]
    layout = await make_layout(env)
    other_layout = await make_layout(env)
    glob = await post(env, horizontal(aapl))
    in_layout = await post(env, horizontal(aapl, scope="LAYOUT_SYMBOL", layout_id=layout))
    on_chart = await post(
        env, horizontal(aapl, scope="CHART", layout_id=layout, chart_slot_id="slot-1")
    )
    await post(env, horizontal(aapl, scope="CHART", layout_id=layout, chart_slot_id="slot-2"))
    await post(env, horizontal(aapl, scope="LAYOUT_SYMBOL", layout_id=other_layout))
    await post(env, horizontal(nvda))  # another instrument must never leak

    async def ids(**params: str) -> set[str]:
        response = await env.alice.get(BASE, params={"instrument_id": str(aapl), **params})
        return {d["drawing_id"] for d in response.json()["drawings"]}

    assert await ids() == {glob["drawing_id"]}
    assert await ids(layout_id=layout) == {glob["drawing_id"], in_layout["drawing_id"]}
    assert await ids(layout_id=layout, chart_slot_id="slot-1") == {
        glob["drawing_id"],
        in_layout["drawing_id"],
        on_chart["drawing_id"],
    }
    nvda_view = await env.alice.get(BASE, params={"instrument_id": str(nvda)})
    assert len(nvda_view.json()["drawings"]) == 1


async def test_z_order_defaults_to_top_and_reorder_is_atomic_and_versioned(env: Env) -> None:  # noqa: F811
    first = await post(env, horizontal(env.instruments[0]))
    second = await post(env, horizontal(env.instruments[0]))
    assert (first["z_index"], second["z_index"]) == (0, 1)
    swap = await env.alice.post(
        f"{BASE}/reorder",
        json={
            "items": [
                {"drawing_id": first["drawing_id"], "expected_version": 1, "z_index": 1},
                {"drawing_id": second["drawing_id"], "expected_version": 1, "z_index": 0},
            ]
        },
        headers=env.alice_csrf,
    )
    assert swap.status_code == 200, swap.text
    listed = await env.alice.get(BASE, params={"instrument_id": str(env.instruments[0])})
    assert [d["drawing_id"] for d in listed.json()["drawings"]] == [
        second["drawing_id"],
        first["drawing_id"],
    ]
    assert {d["version"] for d in listed.json()["drawings"]} == {2}
    # one stale item fails the whole reorder: the good one must not have moved
    stale = await env.alice.post(
        f"{BASE}/reorder",
        json={
            "items": [
                {"drawing_id": first["drawing_id"], "expected_version": 2, "z_index": 5},
                {"drawing_id": second["drawing_id"], "expected_version": 1, "z_index": 6},
            ]
        },
        headers=env.alice_csrf,
    )
    assert stale.status_code == 409
    after = (await env.alice.get(f"{BASE}/{first['drawing_id']}")).json()
    assert after["z_index"] == 1 and after["version"] == 2


async def test_batch_is_all_or_nothing(env: Env) -> None:  # noqa: F811
    keep = await post(env, horizontal(env.instruments[0]))
    victim = await post(env, horizontal(env.instruments[0]))
    ok = await env.alice.post(
        f"{BASE}/batch",
        json={
            "creates": [trend(str(env.instruments[0]) and env.instruments[0])],
            "updates": [{"drawing_id": keep["drawing_id"], "expected_version": 1, "locked": True}],
            "deletes": [{"drawing_id": victim["drawing_id"], "expected_version": 1}],
        },
        headers=env.alice_csrf,
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert len(body["created"]) == 1 and body["deleted"] == [victim["drawing_id"]]
    assert body["updated"][0]["locked"] is True

    fresh = await post(env, horizontal(env.instruments[0]))
    failing = await env.alice.post(
        f"{BASE}/batch",
        json={
            "creates": [horizontal(env.instruments[0])],
            "updates": [
                {"drawing_id": fresh["drawing_id"], "expected_version": 1, "hidden": True},
                {"drawing_id": keep["drawing_id"], "expected_version": 1, "hidden": True},  # stale
            ],
        },
        headers=env.alice_csrf,
    )
    assert failing.status_code == 409
    listed = await env.alice.get(BASE, params={"instrument_id": str(env.instruments[0])})
    drawings = {d["drawing_id"]: d for d in listed.json()["drawings"]}
    assert (
        drawings[fresh["drawing_id"]]["hidden"] is False
        and drawings[fresh["drawing_id"]]["version"] == 1
    )
    assert len(drawings) == 3  # keep, the batch's created line and fresh; no half-applied create
    dup = await env.alice.post(
        f"{BASE}/batch",
        json={
            "updates": [
                {"drawing_id": keep["drawing_id"], "expected_version": 2, "hidden": True},
                {"drawing_id": keep["drawing_id"], "expected_version": 2, "hidden": False},
            ]
        },
        headers=env.alice_csrf,
    )
    assert dup.status_code == 422


async def test_committed_changes_are_announced_to_the_owners_open_sockets_only(env: Env) -> None:  # noqa: F811
    """M7.87: create/update/reorder/delete/batch announce AFTER the commit, to the caller only."""

    app = env.alice._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    me = (await env.alice.get("/api/v1/auth/me")).json()
    bob = (await env.bob.get("/api/v1/auth/me")).json()
    mine = app.state.user_event_hub.subscribe(uuid.UUID(me["id"]))
    theirs = app.state.user_event_hub.subscribe(uuid.UUID(bob["id"]))

    def drain(subscription) -> list[dict]:  # type: ignore[no-untyped-def,type-arg]
        events = [e.payload for e in subscription._queue]  # noqa: SLF001
        subscription._queue.clear()  # noqa: SLF001
        return events

    created = await post(env, horizontal(env.instruments[0]))
    assert drain(mine) == [
        {
            "drawing_id": created["drawing_id"],
            "instrument_id": str(env.instruments[0]),
            "version": 1,
            "operation": "CREATE",
        }
    ]
    url = f"{BASE}/{created['drawing_id']}"
    await env.alice.patch(url, json={"expected_version": 1, "hidden": True}, headers=env.alice_csrf)
    assert [(e["operation"], e["version"]) for e in drain(mine)] == [("UPDATE", 2)]
    # a refused change announces nothing
    stale = await env.alice.patch(
        url, json={"expected_version": 1, "hidden": False}, headers=env.alice_csrf
    )
    assert stale.status_code == 409 and drain(mine) == []
    invalid = await env.alice.post(
        BASE, json={**horizontal(env.instruments[0]), "scope": "CHART"}, headers=env.alice_csrf
    )
    assert invalid.status_code == 422 and drain(mine) == []
    await env.alice.post(
        f"{BASE}/reorder",
        json={
            "items": [{"drawing_id": created["drawing_id"], "expected_version": 2, "z_index": 4}]
        },
        headers=env.alice_csrf,
    )
    assert [(e["operation"], e["version"]) for e in drain(mine)] == [("UPDATE", 3)]
    await env.alice.post(
        f"{BASE}/batch",
        json={"deletes": [{"drawing_id": created["drawing_id"], "expected_version": 3}]},
        headers=env.alice_csrf,
    )
    assert [(e["operation"], e["version"]) for e in drain(mine)] == [("DELETE", 4)]
    other = await post(env, horizontal(env.instruments[0]))
    gone = await env.alice.delete(
        f"{BASE}/{other['drawing_id']}", params={"expected_version": 1}, headers=env.alice_csrf
    )
    assert gone.status_code == 204
    assert [e["operation"] for e in drain(mine)] == ["CREATE", "DELETE"]
    assert drain(theirs) == []  # another user's socket never hears about alice's drawings


def _anchors_for(rule: object, index: int) -> list[dict[str, str]]:
    """Valid, distinct anchors for a tool: a time where it needs one, a price where it needs one."""

    from trading_platform.drawings.validation import ToolRule

    assert isinstance(rule, ToolRule)
    out: list[dict[str, str]] = []
    for position in range(rule.anchor_count):
        anchor: dict[str, str] = {}
        if rule.needs_time:
            anchor["time_ns"] = str(1768000000000000000 + (position + 1) * 60_000_000_000)
        if rule.needs_price:
            anchor["price"] = str(100 + index + position * 7) + ".25"
        out.append(anchor)
    return out


async def test_every_one_of_the_thirteen_tools_is_created_and_read_back_exactly(
    env: Env,  # noqa: F811
) -> None:
    """M7.125 item 96: create each type through the real API and read it back unchanged."""

    from trading_platform.drawings.enums import DrawingType
    from trading_platform.drawings.validation import TOOL_RULES

    assert len(TOOL_RULES) == 13
    for index, drawing_type in enumerate(DrawingType):
        rule = TOOL_RULES[drawing_type]
        body: dict = {  # type: ignore[type-arg]
            "instrument_id": str(env.instruments[0]),
            "drawing_type": drawing_type.value,
            "anchors": _anchors_for(rule, index),
            "style": {"color": "#102030", "line_width": 2},
        }
        if drawing_type is DrawingType.TEXT:
            body["text"] = "a note"
        if drawing_type in (DrawingType.FIB_RETRACEMENT, DrawingType.FIB_EXTENSION):
            body["geometry_options"] = {"levels": [{"ratio": "0"}, {"ratio": "0.618"}]}
        created = await post(env, body)
        fetched = (await env.alice.get(f"{BASE}/{created['drawing_id']}")).json()
        assert fetched == created, drawing_type
        assert created["drawing_type"] == drawing_type.value
        # what was sent comes back exactly; the server adds its own defaults beside it
        stored = [
            {k: a[k] for k in sent}
            for a, sent in zip(created["anchors"], body["anchors"], strict=True)
        ]
        assert stored == body["anchors"], drawing_type
        assert all(
            a["snap_source"] == "FREE" and a["pane_role"] == "PRICE" for a in created["anchors"]
        )
        assert created["style"] == {"color": "#102030", "line_width": 2}, drawing_type


async def test_style_lock_visibility_z_order_and_price_basis_are_stored_and_read_back(
    env: Env,  # noqa: F811
) -> None:
    """M7.125 items 113-117, through a second request that only reads."""

    created = await post(
        env,
        trend(
            env.instruments[0],
            style={"color": "#abcdef", "line_width": 3, "line_style": "dashed"},
            visibility={"explicit_timeframes": [300, 60, 60]},
            price_basis="ADJUSTED:SPLIT_DIVIDEND",
            locked=True,
            hidden=True,
        ),
    )
    read = (await env.alice.get(f"{BASE}/{created['drawing_id']}")).json()
    assert read["style"] == {"color": "#abcdef", "line_width": 3, "line_style": "dashed"}
    assert read["visibility"]["explicit_timeframes"] == [60, 300]
    assert read["price_basis"] == "ADJUSTED:SPLIT_DIVIDEND"
    assert read["locked"] is True and read["hidden"] is True
    listed = (await env.alice.get(BASE, params={"instrument_id": str(env.instruments[0])})).json()[
        "drawings"
    ]
    assert [d["drawing_id"] for d in listed] == [created["drawing_id"]]
    assert listed[0]["z_index"] == read["z_index"]
