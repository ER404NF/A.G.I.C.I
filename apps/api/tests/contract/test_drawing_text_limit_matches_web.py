"""One text limit for drawings, on both sides of the wire (M7.102; CLOSEOUT 07-06).

The editor used to allow 2000 characters in its input, 4000 in its helper and import check, and
the server stored 2000 while its HTTP schema allowed 4000: text the editor accepted could be
refused by the server. The backend constant is the source of truth; the web constant, the editor
input and the committed OpenAPI contract must agree with it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from trading_platform.api.routes.drawings import DrawingCreate, DrawingPatch
from trading_platform.drawings.validation import (
    MAX_COLOR_TOKEN_CHARS,
    MAX_LEVEL_LABEL_CHARS,
    MAX_TEXT_CHARS,
)

REPO = Path(__file__).resolve().parents[4]
WEB = REPO / "apps" / "web" / "src" / "features" / "drawings"


def test_the_limit_is_the_specs_4000() -> None:
    assert MAX_TEXT_CHARS == 4000  # M7.102 "e.g. 4000 characters"


def test_the_web_constant_equals_the_servers() -> None:
    source = (WEB / "drawing-text.ts").read_text(encoding="utf-8")
    match = re.search(r"export const MAX_TEXT_CHARS = (\d+)", source)
    assert match, "drawing-text.ts must export MAX_TEXT_CHARS"
    assert int(match.group(1)) == MAX_TEXT_CHARS


def test_the_editor_input_uses_the_shared_constant_not_a_number_of_its_own() -> None:
    layer = (WEB / "components" / "drawing-layer.tsx").read_text(encoding="utf-8")
    assert "maxLength={MAX_TEXT_CHARS}" in layer
    assert not re.search(r"maxLength=\{\d+\}", layer), "a literal maxLength would drift again"


def test_the_fibonacci_level_limits_equal_the_servers() -> None:
    source = (WEB / "drawing-fib.ts").read_text(encoding="utf-8")
    layer = (WEB / "components" / "drawing-layer.tsx").read_text(encoding="utf-8")
    for name, limit in (
        ("MAX_LEVEL_LABEL_CHARS", MAX_LEVEL_LABEL_CHARS),
        ("MAX_COLOR_TOKEN_CHARS", MAX_COLOR_TOKEN_CHARS),
    ):
        match = re.search(rf"export const {name} = (\d+)", source)
        assert match and int(match.group(1)) == limit, name
        assert f"maxLength={{{name}}}" in layer, name


def test_the_committed_openapi_contract_carries_the_same_limit() -> None:
    schemas = json.loads(
        (REPO / "packages" / "contracts" / "openapi.json").read_text(encoding="utf-8")
    )["components"]["schemas"]
    for name in ("DrawingCreate", "DrawingPatch"):
        text = schemas[name]["properties"]["text"]
        limits = [
            branch["maxLength"] for branch in text.get("anyOf", [text]) if "maxLength" in branch
        ]
        assert limits == [MAX_TEXT_CHARS], (name, limits)


def test_the_live_request_models_publish_the_same_limit() -> None:
    # the schema a client reads must not promise more (or less) than the validator accepts
    for model in (DrawingCreate, DrawingPatch):
        text = model.model_json_schema()["properties"]["text"]
        limits = [
            branch["maxLength"] for branch in text.get("anyOf", [text]) if "maxLength" in branch
        ]
        assert limits == [MAX_TEXT_CHARS], (model.__name__, limits)
