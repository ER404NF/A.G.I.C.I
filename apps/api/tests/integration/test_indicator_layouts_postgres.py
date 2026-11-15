"""Indicator layouts end to end: real app, auth, CSRF, real PostgreSQL, two users (M6.191-199)."""

from __future__ import annotations

import pytest

from tests.integration.test_watchlists_routes_postgres import Env, env  # noqa: F401

BASE = "/api/v1/chart-indicator-layouts"


async def make_layout(world: Env, name: str = "Default Analysis", **extra: object) -> dict:  # type: ignore[type-arg]
    response = await world.alice.post(BASE, json={"name": name, **extra}, headers=world.alice_csrf)
    assert response.status_code == 201, response.text
    return response.json()


async def add(world: Env, layout: dict, indicator_id: str, **fields: object) -> dict:  # type: ignore[type-arg]
    response = await world.alice.post(
        f"{BASE}/{layout['layout_id']}/instances",
        json={"expected_version": layout["version"], "indicator_id": indicator_id, **fields},
        headers=world.alice_csrf,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_auth_and_csrf_are_required(env: Env) -> None:  # noqa: F811
    assert (await env.alice.post(BASE, json={"name": "x"})).status_code == 403
    assert (
        await env.alice.post(BASE, json={"name": "x"}, headers={"X-CSRF-Token": "forged"})
    ).status_code == 403
    assert (await env.alice.get(BASE)).json() == {"layouts": []}  # the first use is EMPTY


async def test_a_layout_holds_validated_instances_in_order(env: Env) -> None:  # noqa: F811
    layout = await make_layout(env)
    assert layout["version"] == 1 and layout["instances"] == [] and layout["is_default"] is False
    layout = await add(env, layout, "ema", parameters={"length": 20})
    layout = await add(env, layout, "rsi")
    layout = await add(env, layout, "macd", style={"color": "accent", "pane_height_ratio": 0.25})
    assert layout["version"] == 4
    assert [i["indicator_id"] for i in layout["instances"]] == ["ema", "rsi", "macd"]
    assert [i["pane_order"] for i in layout["instances"]] == [0, 1, 2]
    # defaults are filled by the registry, so the stored parameters are complete
    assert layout["instances"][0]["parameters"] == {"length": 20}
    assert layout["instances"][1]["parameters"] == {"length": 14}
    assert layout["instances"][2]["parameters"] == {"fast": 12, "slow": 26, "signal": 9}
    fetched = (await env.alice.get(f"{BASE}/{layout['layout_id']}")).json()
    assert fetched == layout


async def test_invalid_parameters_and_style_are_refused_and_change_nothing(env: Env) -> None:  # noqa: F811
    layout = await make_layout(env)
    bad = [
        {"indicator_id": "rsi", "parameters": {"length": 0}},
        {"indicator_id": "macd", "parameters": {"fast": 30, "slow": 10}},
        {"indicator_id": "nope"},
        {"indicator_id": "atr", "parameters": {"source": "HL2"}},
        {"indicator_id": "rsi", "style": {"length": 99}},  # a formula value hiding in style
        {"indicator_id": "rsi", "style": {"color": 5}},
        {"indicator_id": "rsi", "style": {"pane_height_ratio": 0.9}},
    ]
    for payload in bad:
        response = await env.alice.post(
            f"{BASE}/{layout['layout_id']}/instances",
            json={"expected_version": layout["version"], **payload},
            headers=env.alice_csrf,
        )
        assert response.status_code == 422, payload
    unchanged = (await env.alice.get(f"{BASE}/{layout['layout_id']}")).json()
    assert unchanged["version"] == 1 and unchanged["instances"] == []


async def test_a_stale_write_is_a_409_with_the_current_version(env: Env) -> None:  # noqa: F811
    layout = await make_layout(env)
    await add(env, layout, "rsi")  # another tab changes it: version 2
    stale = await env.alice.post(
        f"{BASE}/{layout['layout_id']}/instances",
        json={"expected_version": 1, "indicator_id": "ema"},
        headers=env.alice_csrf,
    )
    assert stale.status_code == 409
    error = stale.json()["error"]
    assert error["code"] == "CHART_LAYOUT_VERSION_CONFLICT"
    assert error["details"]["current_version"] == 2
    current = (await env.alice.get(f"{BASE}/{layout['layout_id']}")).json()
    assert len(current["instances"]) == 1  # the stale write changed nothing


async def test_update_hide_collapse_and_remove_an_instance(env: Env) -> None:  # noqa: F811
    layout = await make_layout(env)
    layout = await add(env, layout, "rsi")
    instance_id = layout["instances"][0]["instance_id"]
    url = f"{BASE}/{layout['layout_id']}/instances/{instance_id}"
    changed = await env.alice.patch(
        url,
        json={
            "expected_version": layout["version"],
            "parameters": {"length": 21},
            "style": {"color": "warning"},
            "visible": False,
            "collapsed": True,
        },
        headers=env.alice_csrf,
    )
    assert changed.status_code == 200
    instance = changed.json()["instances"][0]
    assert instance["parameters"] == {"length": 21} and instance["style"] == {"color": "warning"}
    assert instance["visible"] is False and instance["collapsed"] is True  # hide != remove
    removed = await env.alice.delete(
        f"{url}?expected_version={changed.json()['version']}", headers=env.alice_csrf
    )
    assert removed.status_code == 200 and removed.json()["instances"] == []
    missing = await env.alice.delete(
        f"{url}?expected_version={removed.json()['version']}", headers=env.alice_csrf
    )
    assert missing.status_code == 404


async def test_reorder_needs_every_instance_exactly_once(env: Env) -> None:  # noqa: F811
    layout = await make_layout(env)
    for indicator in ("ema", "rsi", "macd"):
        layout = await add(env, layout, indicator)
    ids = [i["instance_id"] for i in layout["instances"]]
    reordered = await env.alice.post(
        f"{BASE}/{layout['layout_id']}/reorder",
        json={"expected_version": layout["version"], "instance_ids": [ids[2], ids[0], ids[1]]},
        headers=env.alice_csrf,
    )
    assert reordered.status_code == 200
    assert [i["indicator_id"] for i in reordered.json()["instances"]] == ["macd", "ema", "rsi"]
    for wrong in ([ids[0], ids[1]], [ids[0], ids[0], ids[1]], [*ids, ids[0]]):
        response = await env.alice.post(
            f"{BASE}/{layout['layout_id']}/reorder",
            json={"expected_version": reordered.json()["version"], "instance_ids": wrong},
            headers=env.alice_csrf,
        )
        assert response.status_code == 422


async def test_only_one_default_layout_and_it_follows_the_user(env: Env) -> None:  # noqa: F811
    first = await make_layout(env, "First", is_default=True)
    second = await make_layout(env, "Second", is_default=True)
    layouts = {item["name"]: item for item in (await env.alice.get(BASE)).json()["layouts"]}
    assert layouts["First"]["is_default"] is False and layouts["Second"]["is_default"] is True
    assert layouts["First"]["version"] > first["version"]  # demoting it counts as a change
    switched = await env.alice.patch(
        f"{BASE}/{first['layout_id']}",
        json={"expected_version": layouts["First"]["version"], "is_default": True},
        headers=env.alice_csrf,
    )
    assert switched.json()["is_default"] is True
    listing = (await env.alice.get(BASE)).json()["layouts"]
    assert [
        item["is_default"]
        for item in listing
        if item["layout_id"] in {first["layout_id"], second["layout_id"]}
    ].count(True) == 1


async def test_rename_archive_and_limits(env: Env) -> None:  # noqa: F811
    layout = await make_layout(env, "  Spaces   inside  ")
    assert layout["name"] == "Spaces inside"  # whitespace normalised
    renamed = await env.alice.patch(
        f"{BASE}/{layout['layout_id']}",
        json={"expected_version": 1, "name": "Renamed"},
        headers=env.alice_csrf,
    )
    assert renamed.json()["name"] == "Renamed" and renamed.json()["version"] == 2
    archived = await env.alice.post(
        f"{BASE}/{layout['layout_id']}/archive",
        json={"expected_version": 2},
        headers=env.alice_csrf,
    )
    assert archived.status_code == 204
    assert (await env.alice.get(f"{BASE}/{layout['layout_id']}")).status_code == 404
    assert (await env.alice.get(BASE)).json() == {"layouts": []}
    full = await make_layout(env, "Full")
    for _ in range(20):
        full = await add(env, full, "sma")
    over = await env.alice.post(
        f"{BASE}/{full['layout_id']}/instances",
        json={"expected_version": full["version"], "indicator_id": "sma"},
        headers=env.alice_csrf,
    )
    assert over.status_code == 422  # a bounded number of panes


async def test_another_users_layout_is_indistinguishable_from_a_missing_one(env: Env) -> None:  # noqa: F811
    layout = await make_layout(env)
    url = f"{BASE}/{layout['layout_id']}"
    assert (await env.bob.get(url)).status_code == 404
    assert (await env.bob.get(BASE)).json() == {"layouts": []}
    attempts = [
        env.bob.patch(url, json={"expected_version": 1, "name": "hijack"}, headers=env.bob_csrf),
        env.bob.post(
            f"{url}/instances",
            json={"expected_version": 1, "indicator_id": "rsi"},
            headers=env.bob_csrf,
        ),
        env.bob.post(f"{url}/archive", json={"expected_version": 1}, headers=env.bob_csrf),
    ]
    for attempt in attempts:
        assert (await attempt).status_code == 404
    intact = (await env.alice.get(url)).json()
    assert intact["name"] == layout["name"] and intact["version"] == 1


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
async def test_bad_names_are_rejected(env: Env, name: str) -> None:  # noqa: F811
    response = await env.alice.post(BASE, json={"name": name}, headers=env.alice_csrf)
    assert response.status_code == 422
