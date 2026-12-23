"""Strict per-type drawing schemas (M7.82). Pure: no database, no clock.

Nothing is silently corrected. An anchor count that does not match the tool, a horizontal line with
a time, a Fibonacci level that is not a decimal, a style key that is not presentation: all raise
``InvalidDrawingError``. Prices stay exact decimal strings; times are decimal strings of canonical
UTC nanoseconds (they exceed 2**53, so JSON numbers would lose them).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from trading_platform.drawings.enums import DrawingScope, DrawingType, SnapSource

# M7.114: the global versions of the drawing format and of the geometry rules. The geometry version
# is bumped only together with a migration; a changed Fibonacci formula is never silently
# reinterpreted. apps/web/src/features/drawings/drawing-export.ts declares the same two numbers
# (tests/contract).
DRAWING_SCHEMA_VERSION = 1
DRAWING_GEOMETRY_VERSION = 1

MAX_ANCHORS = 3
# M7.102: "Maximum text length configurable, e.g. 4000 characters". ONE limit: the HTTP schema, the
# domain validator, the editor input and the import check all use it (a contract test compares the
# web constant with this one), so text the editor accepts is text the server stores.
MAX_TEXT_CHARS = 4000
MAX_FIB_LEVELS = 24
MAX_EXPLICIT_TIMEFRAMES = 50
MAX_JSON_FIELD_CHARS = 8192
MAX_TIME_NS = 2**63 - 1
MAX_PRICE_DIGITS = 30
FIB_RATIO_BOUND = Decimal(1000)

_DECIMAL = re.compile(r"^-?\d+(\.\d+)?$")
_NS = re.compile(r"^\d{1,19}$")
_PRICE_BASIS = re.compile(r"^(RAW|ADJUSTED:[A-Z0-9_]{1,40})$")
MAX_COLOR_TOKEN_CHARS = 40
MAX_LEVEL_LABEL_CHARS = 40
_TOKEN = re.compile(rf"^[A-Za-z0-9_.#:-]{{1,{MAX_COLOR_TOKEN_CHARS}}}$")
_LINE_STYLES = ("solid", "dashed", "dotted")
_PANE_ROLE = "PRICE"  # M7.56: v1 is the price pane only, but the column exists for later panes


class InvalidDrawingError(Exception):
    """A drawing (or a piece of one) is invalid; the message says why."""


@dataclass(frozen=True)
class ToolRule:
    anchor_count: int
    needs_time: bool
    needs_price: bool
    supports_text: bool
    line_extension: bool  # has extend_left / extend_right options


_TR = ToolRule
TOOL_RULES: dict[DrawingType, ToolRule] = {
    DrawingType.TREND_LINE: _TR(2, True, True, True, True),
    DrawingType.RAY: _TR(2, True, True, False, False),
    DrawingType.HORIZONTAL_RAY: _TR(1, True, True, True, False),
    DrawingType.HORIZONTAL_LINE: _TR(1, False, True, True, False),
    DrawingType.VERTICAL_LINE: _TR(1, True, False, False, False),
    DrawingType.RECTANGLE: _TR(2, True, True, True, False),
    DrawingType.ARROW: _TR(2, True, True, True, False),
    DrawingType.TEXT: _TR(1, True, True, True, False),
    DrawingType.PRICE_RANGE: _TR(2, True, True, False, False),
    DrawingType.DATE_RANGE: _TR(2, True, True, False, False),
    DrawingType.DATE_PRICE_RANGE: _TR(2, True, True, False, False),
    DrawingType.FIB_RETRACEMENT: _TR(2, True, True, False, False),
    DrawingType.FIB_EXTENSION: _TR(3, True, True, False, False),
}
_DISTINCT_ANCHOR_TYPES = {DrawingType.TREND_LINE, DrawingType.RAY, DrawingType.ARROW}

# M7.103: presentation only. A key outside this list is refused, never stored.
STYLE_KEYS: dict[str, type | tuple[type, ...]] = {
    "color": str,
    "line_width": int,
    "line_style": str,
    "fill_color": str,
    "fill_opacity": (int, float),
    "text_color": str,
    "background_color": str,
    "font_size": int,
    "bold": bool,
    "italic": bool,
}


_NUMERIC_BOUNDS: dict[str, tuple[float, float]] = {
    "line_width": (1, 10),
    "font_size": (8, 72),
    "fill_opacity": (0, 1),
}


def parse_drawing_type(raw: str) -> DrawingType:
    try:
        return DrawingType(raw)
    except ValueError as exc:
        raise InvalidDrawingError(f"unknown drawing type {raw!r}") from exc


def parse_decimal(raw: object, label: str) -> str:
    """An exact decimal string (never a float), canonical enough to compare by value."""

    if isinstance(raw, bool) or not isinstance(raw, str) or not _DECIMAL.match(raw):
        raise InvalidDrawingError(f"{label} must be a decimal string")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise InvalidDrawingError(f"{label} must be a decimal string") from exc
    if len(raw.lstrip("-").replace(".", "")) > MAX_PRICE_DIGITS:
        raise InvalidDrawingError(f"{label} has too many digits")
    if not value.is_finite():
        raise InvalidDrawingError(f"{label} must be finite")
    return raw


def validate_anchor(drawing_type: DrawingType, raw: object) -> dict[str, Any]:
    rule = TOOL_RULES[drawing_type]
    if not isinstance(raw, dict):
        raise InvalidDrawingError("an anchor must be an object")
    unknown = set(raw) - {
        "time_ns",
        "price",
        "logical_bar_key",
        "pane_role",
        "snap_source",
        "snap_source_instance_id",
    }
    if unknown:
        raise InvalidDrawingError(f"unknown anchor field(s): {sorted(unknown)}")

    time_ns = raw.get("time_ns")
    price = raw.get("price")
    if rule.needs_time:
        if not isinstance(time_ns, str) or not _NS.match(time_ns) or int(time_ns) > MAX_TIME_NS:
            raise InvalidDrawingError("time_ns must be canonical UTC nanoseconds as a string")
    elif time_ns is not None:
        raise InvalidDrawingError(f"{drawing_type.value} anchors carry no time")
    if rule.needs_price:
        price = parse_decimal(price, "price")
    elif price is not None:
        raise InvalidDrawingError(f"{drawing_type.value} anchors carry no price")

    key = raw.get("logical_bar_key")
    if key is not None and (not isinstance(key, str) or not 1 <= len(key) <= 128):
        raise InvalidDrawingError("logical_bar_key must be a short string")
    pane_role = raw.get("pane_role", _PANE_ROLE)
    if pane_role != _PANE_ROLE:
        raise InvalidDrawingError("only the PRICE pane is supported in v1")
    snap_source = raw.get("snap_source", SnapSource.FREE.value)
    if snap_source not in {member.value for member in SnapSource}:
        raise InvalidDrawingError("snap_source is not recognised")
    instance = raw.get("snap_source_instance_id")
    if instance is not None and (not isinstance(instance, str) or not 1 <= len(instance) <= 64):
        raise InvalidDrawingError("snap_source_instance_id must be a short string")
    if instance is not None and snap_source != SnapSource.INDICATOR.value:
        raise InvalidDrawingError("snap_source_instance_id only applies to an INDICATOR snap")

    return {
        "time_ns": time_ns,
        "price": price,
        "logical_bar_key": key,
        "pane_role": pane_role,
        "snap_source": snap_source,
        "snap_source_instance_id": instance,
    }


def validate_anchors(drawing_type: DrawingType, raw: object) -> list[dict[str, Any]]:
    rule = TOOL_RULES[drawing_type]
    if not isinstance(raw, list) or len(raw) != rule.anchor_count:
        raise InvalidDrawingError(
            f"{drawing_type.value} needs exactly {rule.anchor_count} anchor(s)"
        )
    anchors = [validate_anchor(drawing_type, item) for item in raw]
    if drawing_type in _DISTINCT_ANCHOR_TYPES and (
        anchors[0]["time_ns"] == anchors[1]["time_ns"]
        and _same_price(anchors[0]["price"], anchors[1]["price"])
    ):
        raise InvalidDrawingError("the two anchors are identical")
    return anchors


def _same_price(a: str, b: str) -> bool:
    return Decimal(a) == Decimal(b)


def validate_style(style: object) -> dict[str, Any]:
    if not isinstance(style, dict):
        raise InvalidDrawingError("style must be an object")
    clean: dict[str, Any] = {}
    for key, value in style.items():
        expected = STYLE_KEYS.get(key)
        if expected is None:
            raise InvalidDrawingError(f"style key {key!r} is not a presentation setting")
        if (isinstance(value, bool) and expected is not bool) or not isinstance(value, expected):
            raise InvalidDrawingError(f"style {key!r} has the wrong type")
        if isinstance(value, str) and not _TOKEN.match(value):
            raise InvalidDrawingError(f"style {key!r} must be a short token or colour")
        if key == "line_style" and value not in _LINE_STYLES:
            raise InvalidDrawingError(f"line_style must be one of {_LINE_STYLES}")
        if isinstance(value, int | float) and not isinstance(value, bool):
            low, high = _NUMERIC_BOUNDS.get(key, (None, None))
            if low is not None and high is not None and not low <= value <= high:
                raise InvalidDrawingError(f"style {key!r} must be within {low}-{high}")
        clean[key] = value
    return clean


def validate_visibility(raw: object) -> dict[str, Any]:
    """M7.52: a policy, not per-timeframe clones. An explicit list overrides min/max."""

    if not isinstance(raw, dict):
        raise InvalidDrawingError("visibility must be an object")
    unknown = set(raw) - {"min_timeframe_seconds", "max_timeframe_seconds", "explicit_timeframes"}
    if unknown:
        raise InvalidDrawingError(f"unknown visibility field(s): {sorted(unknown)}")
    low = raw.get("min_timeframe_seconds")
    high = raw.get("max_timeframe_seconds")
    explicit = raw.get("explicit_timeframes")

    def whole(value: object, label: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise InvalidDrawingError(f"{label} must be whole seconds above zero")
        return value

    if low is not None:
        low = whole(low, "min_timeframe_seconds")
    if high is not None:
        high = whole(high, "max_timeframe_seconds")
    if low is not None and high is not None and low > high:
        raise InvalidDrawingError("min_timeframe_seconds exceeds max_timeframe_seconds")
    if explicit is not None:
        if (
            not isinstance(explicit, list)
            or not explicit
            or len(explicit) > MAX_EXPLICIT_TIMEFRAMES
        ):
            raise InvalidDrawingError("explicit_timeframes must be a non-empty short list")
        explicit = sorted({whole(v, "explicit_timeframes") for v in explicit})
    return {
        "min_timeframe_seconds": low,
        "max_timeframe_seconds": high,
        "explicit_timeframes": explicit,
    }


def validate_text(drawing_type: DrawingType, raw: object) -> str | None:
    rule = TOOL_RULES[drawing_type]
    if raw is None:
        if drawing_type is DrawingType.TEXT:
            raise InvalidDrawingError("a text drawing needs text")
        return None
    if not rule.supports_text:
        raise InvalidDrawingError(f"{drawing_type.value} does not carry text")
    if not isinstance(raw, str):
        raise InvalidDrawingError("text must be a string")
    if len(raw) > MAX_TEXT_CHARS:
        raise InvalidDrawingError(f"text is limited to {MAX_TEXT_CHARS} characters")
    if any(ord(c) < 32 and c not in "\n\t" for c in raw):
        raise InvalidDrawingError("text contains control characters")
    if drawing_type is DrawingType.TEXT and not raw.strip():
        raise InvalidDrawingError("a text drawing needs text")
    return raw


def _fib_level(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise InvalidDrawingError("a Fibonacci level must be an object")
    unknown = set(raw) - {"ratio", "visible", "color_token", "line_width", "line_style", "label"}
    if unknown:
        raise InvalidDrawingError(f"unknown level field(s): {sorted(unknown)}")
    ratio = parse_decimal(raw.get("ratio"), "level ratio")
    if abs(Decimal(ratio)) > FIB_RATIO_BOUND:
        raise InvalidDrawingError("a level ratio must be within -1000 to 1000")
    visible = raw.get("visible", True)
    if not isinstance(visible, bool):
        raise InvalidDrawingError("level visible must be a boolean")
    width = raw.get("line_width", 1)
    if isinstance(width, bool) or not isinstance(width, int) or not 1 <= width <= 10:
        raise InvalidDrawingError("level line_width must be 1-10")
    style = raw.get("line_style", "solid")
    if style not in _LINE_STYLES:
        raise InvalidDrawingError(f"level line_style must be one of {_LINE_STYLES}")
    token = raw.get("color_token", "fib-default")
    if not isinstance(token, str) or not _TOKEN.match(token):
        raise InvalidDrawingError("level color_token must be a short token")
    label = raw.get("label")
    if label is not None and (not isinstance(label, str) or len(label) > MAX_LEVEL_LABEL_CHARS):
        raise InvalidDrawingError(f"a level label is limited to {MAX_LEVEL_LABEL_CHARS} characters")
    return {
        "ratio": ratio,
        "visible": visible,
        "color_token": token,
        "line_width": width,
        "line_style": style,
        "label": label,
    }


def validate_geometry_options(drawing_type: DrawingType, raw: object) -> dict[str, Any]:
    """Type-specific options (M7.81). Text is stored here too (the table has no text column)."""

    if not isinstance(raw, dict):
        raise InvalidDrawingError("geometry_options must be an object")
    options = {k: v for k, v in raw.items() if k != "text"}
    rule = TOOL_RULES[drawing_type]
    allowed: set[str] = set()
    if rule.line_extension:
        allowed |= {"extend_left", "extend_right"}
    if drawing_type in (DrawingType.FIB_RETRACEMENT, DrawingType.FIB_EXTENSION):
        allowed |= {"calculation_mode", "extend_left", "extend_right", "levels"}
    if drawing_type is DrawingType.FIB_RETRACEMENT:
        allowed |= {"reverse"}
    elif drawing_type is DrawingType.FIB_EXTENSION and options.get("reverse") is False:
        del options["reverse"]  # stored by earlier builds; the extension has no reverse (ADR-0098)
    unknown = set(options) - allowed
    if unknown:
        raise InvalidDrawingError(
            f"{drawing_type.value} does not take option(s): {sorted(unknown)}"
        )
    clean: dict[str, Any] = {}
    for flag in ("extend_left", "extend_right", "reverse"):
        if flag in options:
            if not isinstance(options[flag], bool):
                raise InvalidDrawingError(f"{flag} must be a boolean")
            clean[flag] = options[flag]
    if "calculation_mode" in options:
        mode = options["calculation_mode"]
        allowed_modes: tuple[str, ...] = ("AUTO", "LINEAR", "LOG")
        if drawing_type is DrawingType.FIB_EXTENSION:
            allowed_modes = ("LINEAR",)  # M7.42: only the platform's linear formula exists
        if mode not in allowed_modes:
            raise InvalidDrawingError(f"calculation_mode must be one of {allowed_modes}")
        clean["calculation_mode"] = mode
    if drawing_type in (DrawingType.FIB_RETRACEMENT, DrawingType.FIB_EXTENSION):
        levels = options.get("levels")
        if not isinstance(levels, list) or not 1 <= len(levels) <= MAX_FIB_LEVELS:
            raise InvalidDrawingError(f"levels must be a list of 1-{MAX_FIB_LEVELS} levels")
        clean["levels"] = [_fib_level(level) for level in levels]
        clean.setdefault(
            "calculation_mode", "AUTO" if drawing_type is DrawingType.FIB_RETRACEMENT else "LINEAR"
        )
    if drawing_type is DrawingType.FIB_RETRACEMENT:
        clean.setdefault("reverse", False)
    return clean


def validate_scope(
    scope: str, layout_id: object, chart_slot_id: object
) -> tuple[DrawingScope, str | None]:
    try:
        parsed = DrawingScope(scope)
    except ValueError as exc:
        raise InvalidDrawingError(f"unknown scope {scope!r}") from exc
    if parsed is not DrawingScope.GLOBAL_SYMBOL and layout_id is None:
        raise InvalidDrawingError(f"scope {parsed.value} needs a layout")
    if parsed is DrawingScope.CHART:
        if not isinstance(chart_slot_id, str) or not 1 <= len(chart_slot_id) <= 64:
            raise InvalidDrawingError("scope CHART needs a chart_slot_id")
        return parsed, chart_slot_id
    if chart_slot_id is not None:
        raise InvalidDrawingError("chart_slot_id only applies to scope CHART")
    return parsed, None


def validate_price_basis(raw: object) -> str:
    if not isinstance(raw, str) or not _PRICE_BASIS.match(raw):
        raise InvalidDrawingError("price_basis must be RAW or ADJUSTED:<PROFILE>")
    return raw


def validate_z_index(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not -1_000_000 <= raw <= 1_000_000:
        raise InvalidDrawingError("z_index must be a whole number within one million")
    return raw
