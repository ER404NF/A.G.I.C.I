"""A password may go into the API and never come out of it (ADR-0103).

Follows every reference from every response, so a password nested deep in an answer is found too.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from trading_platform.main import create_app

INPUTS = {"LoginRequest", "OwnerCreateIn", "PasswordResetIn"}


def _references(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        if isinstance(node.get("$ref"), str):
            yield node["$ref"].rsplit("/", 1)[-1]
        for value in node.values():
            yield from _references(value)
    elif isinstance(node, list):
        for value in node:
            yield from _references(value)


def _reachable(node: Any, schemas: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    waiting = list(_references(node))
    while waiting:
        name = waiting.pop()
        if name not in found:
            found.add(name)
            waiting.extend(_references(schemas[name]))
    return found


def test_only_three_inputs_take_a_password_and_no_response_holds_one(settings_factory) -> None:  # type: ignore[no-untyped-def]
    document = create_app(settings_factory(app_env="test")).openapi()
    schemas = document["components"]["schemas"]
    with_password = {n for n, s in schemas.items() if "password" in s.get("properties", {})}
    assert with_password == INPUTS
    for name in INPUTS:
        field = schemas[name]["properties"]["password"]
        assert field["writeOnly"] is True and field["format"] == "password"
        assert "default" not in field and "example" not in field and "examples" not in field
    responses = [
        operation["responses"]
        for path in document["paths"].values()
        for operation in path.values()
        if isinstance(operation, dict) and "responses" in operation
    ]
    answered = _reachable(responses, schemas)
    assert answered and not answered & INPUTS
