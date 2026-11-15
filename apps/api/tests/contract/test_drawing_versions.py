"""
M7.114: the drawing schema and geometry versions are two global numbers, and the server and the web
client must agree on them. A drawing exported by one side is refused by the other if they ever
differ.
"""

from __future__ import annotations

import re
from pathlib import Path

from trading_platform.drawings.validation import DRAWING_GEOMETRY_VERSION, DRAWING_SCHEMA_VERSION

WEB = (
    Path(__file__).resolve().parents[4]
    / "apps"
    / "web"
    / "src"
    / "features"
    / "drawings"
    / "drawing-export.ts"
)


def _web_constant(name: str) -> int:
    match = re.search(rf"export const {name} = (\d+)", WEB.read_text(encoding="utf-8"))
    assert match is not None, f"{name} is not declared in {WEB.name}"
    return int(match.group(1))


def test_both_versions_are_one_for_now() -> None:
    assert (DRAWING_SCHEMA_VERSION, DRAWING_GEOMETRY_VERSION) == (1, 1)


def test_the_server_and_the_web_client_declare_the_same_versions() -> None:
    assert _web_constant("DRAWING_SCHEMA_VERSION") == DRAWING_SCHEMA_VERSION
    assert _web_constant("DRAWING_GEOMETRY_VERSION") == DRAWING_GEOMETRY_VERSION
