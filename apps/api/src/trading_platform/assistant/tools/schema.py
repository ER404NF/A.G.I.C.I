"""A small, strict JSON Schema subset for tool parameters and results (M10.9).

A tool's schema is the contract the model's arguments are held to, so it is checked twice: once when
the tool is registered (a keyword this validator does not implement is refused, because a schema
whose rules are silently ignored would validate nothing) and once for every call. The subset is just
what a read-only tool needs: objects that refuse unknown fields, strings (length, pattern, enum,
uuid / date-time / date), integers and numbers (bounds), booleans and arrays (item schema, size,
uniqueness).

Types are strict. A boolean is not an integer, a number must be finite, a date-time must carry a
time zone, a uuid must be written in its canonical hyphenated form. Violations name the path and the
rule, never the offending value, so a message built from them cannot echo what the model (or a
source it was shown) put in an argument.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

MAX_DEPTH = 6
MAX_VIOLATIONS = 10
FORMATS = frozenset({"uuid", "date-time", "date"})
TYPES = frozenset({"object", "string", "integer", "number", "boolean", "array"})
_PROPERTY_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")

_COMMON = {"type", "description", "enum"}
_BY_TYPE: dict[str, frozenset[str]] = {
    "object": frozenset({"properties", "required", "additionalProperties"}),
    "string": frozenset({"minLength", "maxLength", "pattern", "format"}),
    "integer": frozenset({"minimum", "maximum"}),
    "number": frozenset({"minimum", "maximum"}),
    "boolean": frozenset(),
    "array": frozenset({"items", "minItems", "maxItems", "uniqueItems"}),
}


class UnsupportedSchema(ValueError):
    """A tool schema uses something this validator does not implement or that is unsafe."""


@dataclass(frozen=True)
class Violation:
    path: str
    rule: str

    def __str__(self) -> str:
        return f"{self.path}: {self.rule}"


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _unsupported(path: str, message: str) -> UnsupportedSchema:
    return UnsupportedSchema(f"{path}: {message}")


# -- checking a schema --------------------------------------------------------------------------
def check_schema(schema: Mapping[str, Any], path: str = "parameters", depth: int = 0) -> None:
    """Raise ``UnsupportedSchema`` unless every part of ``schema`` is in the supported subset."""

    if depth > MAX_DEPTH:
        raise _unsupported(path, f"nested deeper than {MAX_DEPTH} levels")
    kind = schema.get("type")
    if not isinstance(kind, str) or kind not in TYPES:
        raise _unsupported(path, f"type must be one of {sorted(TYPES)}")
    allowed = _COMMON | _BY_TYPE[kind]
    for keyword in schema:
        if keyword not in allowed:
            raise _unsupported(path, f"keyword {keyword!r} is not supported for type {kind}")
    if "enum" in schema:
        _check_enum(schema, kind, path)
    if kind == "object":
        _check_object(schema, path, depth)
    elif kind == "string":
        _check_string(schema, path)
    elif kind in ("integer", "number"):
        _check_bounds(schema, "minimum", "maximum", path, integers=kind == "integer")
    elif kind == "array":
        _check_array(schema, path, depth)


def _check_enum(schema: Mapping[str, Any], kind: str, path: str) -> None:
    values = schema["enum"]
    if not isinstance(values, list) or not values:
        raise _unsupported(path, "enum is a non-empty list")
    if kind in ("object", "array"):
        raise _unsupported(path, f"enum is not supported for type {kind}")
    for value in values:
        if validate_value({"type": kind}, value, path):
            raise _unsupported(path, f"an enum value is not of type {kind}")
    if len({json.dumps(v) for v in values}) != len(values):
        raise _unsupported(path, "enum values are unique")


def _check_object(schema: Mapping[str, Any], path: str, depth: int) -> None:
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        raise _unsupported(path, "an object schema lists its properties")
    if schema.get("additionalProperties") is not False:
        raise _unsupported(path, "additionalProperties must be false")
    for name, sub in properties.items():
        if not isinstance(name, str) or _PROPERTY_NAME.fullmatch(name) is None:
            raise _unsupported(path, f"property name {name!r} is not lower_snake_case")
        if not isinstance(sub, dict):
            raise _unsupported(f"{path}.{name}", "a property schema is an object")
        check_schema(sub, f"{path}.{name}", depth + 1)
    required = schema.get("required", [])
    if (
        not isinstance(required, list)
        or not all(isinstance(r, str) for r in required)
        or len(set(required)) != len(required)
    ):
        raise _unsupported(path, "required is a list of unique property names")
    unknown = [r for r in required if r not in properties]
    if unknown:
        raise _unsupported(path, f"required names no such property: {unknown}")


def _check_string(schema: Mapping[str, Any], path: str) -> None:
    _check_bounds(schema, "minLength", "maxLength", path, integers=True, floor=0)
    if "pattern" in schema:
        pattern = schema["pattern"]
        if not isinstance(pattern, str):
            raise _unsupported(path, "pattern is a string")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise _unsupported(path, f"pattern does not compile: {exc}") from None
    if "format" in schema and schema["format"] not in FORMATS:
        raise _unsupported(path, f"format must be one of {sorted(FORMATS)}")


def _check_array(schema: Mapping[str, Any], path: str, depth: int) -> None:
    items = schema.get("items")
    if not isinstance(items, dict):
        raise _unsupported(path, "an array schema gives its items schema")
    check_schema(items, f"{path}[]", depth + 1)
    _check_bounds(schema, "minItems", "maxItems", path, integers=True, floor=0)
    if "uniqueItems" in schema and not isinstance(schema["uniqueItems"], bool):
        raise _unsupported(path, "uniqueItems is a boolean")


def _check_bounds(
    schema: Mapping[str, Any],
    low: str,
    high: str,
    path: str,
    *,
    integers: bool,
    floor: float | None = None,
) -> None:
    check = _is_int if integers else _is_number
    for name in (low, high):
        if name in schema:
            value = schema[name]
            if not check(value):
                raise _unsupported(path, f"{name} is {'an integer' if integers else 'a number'}")
            if isinstance(value, float) and not math.isfinite(value):
                raise _unsupported(path, f"{name} is finite")
            if floor is not None and value < floor:
                raise _unsupported(path, f"{name} is at least {floor:g}")
    if low in schema and high in schema and schema[low] > schema[high]:
        raise _unsupported(path, f"{low} is not above {high}")


# -- checking a value ---------------------------------------------------------------------------
def validate_value(
    schema: Mapping[str, Any], value: object, path: str = "arguments"
) -> list[Violation]:
    """Every way ``value`` breaks ``schema`` (at most ``MAX_VIOLATIONS``), none quoting it."""

    found: list[Violation] = []
    _validate(schema, value, path, found)
    return found[:MAX_VIOLATIONS]


def _validate(schema: Mapping[str, Any], value: object, path: str, out: list[Violation]) -> None:
    kind = schema["type"]
    if not _type_ok(kind, value):
        out.append(Violation(path, f"must be of type {kind}"))
        return
    if "enum" in schema and value not in schema["enum"]:
        out.append(Violation(path, "is not one of the allowed values"))
        return
    if kind == "object":
        _validate_object(schema, value, path, out)  # type: ignore[arg-type]
    elif kind == "string":
        _validate_string(schema, value, path, out)  # type: ignore[arg-type]
    elif kind in ("integer", "number"):
        _validate_number(schema, value, path, out)  # type: ignore[arg-type]
    elif kind == "array":
        _validate_array(schema, value, path, out)  # type: ignore[arg-type]


def _type_ok(kind: str, value: object) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return _is_int(value)
    if kind == "number":
        return _is_int(value) or (isinstance(value, float) and math.isfinite(value))
    if kind == "boolean":
        return isinstance(value, bool)
    return isinstance(value, list)


def _validate_object(
    schema: Mapping[str, Any], value: Mapping[str, Any], path: str, out: list[Violation]
) -> None:
    properties: Mapping[str, Mapping[str, Any]] = schema["properties"]
    for name in schema.get("required", []):
        if name not in value:
            out.append(Violation(f"{path}.{name}", "is required"))
    for name, item in value.items():
        if name not in properties:
            # a field name the model chose is as untrusted as a value: only a plain one is echoed
            shown = name if _PROPERTY_NAME.fullmatch(name) else "<invalid name>"
            out.append(Violation(f"{path}.{shown}", "is not an allowed field"))
        else:
            _validate(properties[name], item, f"{path}.{name}", out)


def _validate_string(
    schema: Mapping[str, Any], value: str, path: str, out: list[Violation]
) -> None:
    if "minLength" in schema and len(value) < schema["minLength"]:
        out.append(Violation(path, f"is shorter than {schema['minLength']} characters"))
    if "maxLength" in schema and len(value) > schema["maxLength"]:
        out.append(Violation(path, f"is longer than {schema['maxLength']} characters"))
    if "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
        out.append(Violation(path, "does not match the required pattern"))
    fmt = schema.get("format")
    if fmt is not None and not _format_ok(fmt, value):
        out.append(Violation(path, f"is not a valid {fmt}"))


def _format_ok(fmt: str, value: str) -> bool:
    try:
        if fmt == "uuid":
            return str(uuid.UUID(value)) == value.lower()
        if fmt == "date":
            return len(value) == 10 and date.fromisoformat(value).isoformat() == value
        parsed = datetime.fromisoformat(value)  # date-time
        return parsed.tzinfo is not None and "T" in value
    except ValueError:
        return False


def _validate_number(
    schema: Mapping[str, Any], value: float, path: str, out: list[Violation]
) -> None:
    if "minimum" in schema and value < schema["minimum"]:
        out.append(Violation(path, f"is below the minimum {schema['minimum']}"))
    if "maximum" in schema and value > schema["maximum"]:
        out.append(Violation(path, f"is above the maximum {schema['maximum']}"))


def _validate_array(
    schema: Mapping[str, Any], value: Sequence[object], path: str, out: list[Violation]
) -> None:
    if "minItems" in schema and len(value) < schema["minItems"]:
        out.append(Violation(path, f"has fewer than {schema['minItems']} items"))
    if "maxItems" in schema and len(value) > schema["maxItems"]:
        out.append(Violation(path, f"has more than {schema['maxItems']} items"))
    for index, item in enumerate(value):
        _validate(schema["items"], item, f"{path}[{index}]", out)
    if schema.get("uniqueItems"):
        keys = [json.dumps(item, sort_keys=True) for item in value]
        if len(set(keys)) != len(keys):
            out.append(Violation(path, "has repeated items"))
