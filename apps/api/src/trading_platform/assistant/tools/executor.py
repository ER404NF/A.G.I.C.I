"""Running one tool call the model asked for, fail closed (M10.8, M10.9, M10.11).

``run_tool_call`` is the whole path from the model's raw call to the text that goes back to it:

1. the tool must exist in the registry and be allowed in this turn's mode;
2. the arguments are parsed STRICTLY (one JSON object, no duplicate keys, no NaN or Infinity, a size
   and depth bound) and are never repaired;
3. they must satisfy the tool's schema (no unknown field, no missing one, every bound);
4. the user must hold the tool's permissions and, for a tool that names a resource, be allowed to
   see that resource;
5. the tool runs under its own time bound;
6. its result must be a JSON object within its size cap and, if the tool declares one, its result
   schema.

Any failure is ``TOOL_CALL_REJECTED`` with a reason from a closed list. Nothing is executed on
guessed arguments, nothing a failing tool raised reaches the model, and a message built for the
model quotes no value the model or a source supplied. The function never raises for a problem the
model caused; cancellation (the user pressed stop, M10.52) is not caught.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from trading_platform.assistant.providers.base import ToolCall
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry, ToolSpec
from trading_platform.assistant.tools.schema import validate_value

MAX_ARGUMENT_BYTES = 16 * 1024
MAX_ARGUMENT_DEPTH = 8
REJECTED = "TOOL_CALL_REJECTED"


class Reason(StrEnum):
    """Why a call was rejected: a closed list (M10.11)."""

    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    POLICY_VIOLATION = "POLICY_VIOLATION"
    MALFORMED_ARGUMENTS = "MALFORMED_ARGUMENTS"
    SCHEMA_VIOLATION = "SCHEMA_VIOLATION"
    UNAUTHORIZED = "UNAUTHORIZED"
    TIMEOUT = "TIMEOUT"
    EXECUTION_ERROR = "EXECUTION_ERROR"
    RESULT_TOO_LARGE = "RESULT_TOO_LARGE"
    RESULT_SHAPE = "RESULT_SHAPE"


@dataclass(frozen=True)
class ToolOutcome:
    """The result of one call. ``content`` is exactly what is appended as the tool message."""

    call: ToolCall
    ok: bool
    content: str
    reason: Reason | None = None
    details: tuple[str, ...] = field(default_factory=tuple)
    duration_ms: float = 0.0
    result_bytes: int = 0


class ArgumentError(ValueError):
    """The model's arguments are not one strict JSON object."""


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ArgumentError("an argument name is repeated")
    return dict(pairs)


def _refuse_constant(name: str) -> Any:
    raise ArgumentError(f"{name} is not a JSON number")


def _finite_float(text: str) -> float:
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ArgumentError("a number is out of range")
    return value


def _depth(value: object, level: int = 1) -> int:
    if isinstance(value, dict):
        return max([level, *(_depth(v, level + 1) for v in value.values())])
    if isinstance(value, list):
        return max([level, *(_depth(v, level + 1) for v in value)])
    return level


def parse_arguments(raw: str) -> dict[str, Any]:
    """The model's arguments as a dict, or ``ArgumentError``. Nothing is repaired or defaulted."""

    if len(raw.encode("utf-8", errors="replace")) > MAX_ARGUMENT_BYTES:
        raise ArgumentError("the arguments are too large")
    try:
        value = json.loads(
            raw,
            object_pairs_hook=_no_duplicates,
            parse_constant=_refuse_constant,
            parse_float=_finite_float,
        )
    except ArgumentError:
        raise
    except (ValueError, RecursionError):
        raise ArgumentError("the arguments are not valid JSON") from None
    if not isinstance(value, dict):
        raise ArgumentError("the arguments are not a JSON object")
    if _depth(value) > MAX_ARGUMENT_DEPTH:
        raise ArgumentError("the arguments are nested too deeply")
    return value


def rejection_content(reason: Reason, details: tuple[str, ...] = ()) -> str:
    """The tool message for a rejected call. Details are validator paths and rules, never values."""

    body: dict[str, Any] = {"error": REJECTED, "reason": reason.value}
    if details:
        body["details"] = list(details)
    return json.dumps(body, separators=(",", ":"))


def _rejected(call: ToolCall, reason: Reason, started: float, *details: str) -> ToolOutcome:
    return ToolOutcome(
        call=call,
        ok=False,
        content=rejection_content(reason, details),
        reason=reason,
        details=details,
        duration_ms=(time.monotonic() - started) * 1000,
    )


async def _allowed(spec: ToolSpec, arguments: dict[str, Any], context: ToolContext) -> bool:
    if not set(spec.required_permissions) <= context.principal.permissions:
        return False
    if spec.authorize is None:
        return True
    try:
        verdict = await asyncio.wait_for(
            spec.authorize(arguments, context), timeout=spec.timeout_ms / 1000
        )
    except Exception:  # an authorizer that fails is an authorizer that said no
        return False
    return verdict is True


async def run_tool_call(
    registry: ToolRegistry, call: ToolCall, context: ToolContext
) -> ToolOutcome:
    started = time.monotonic()
    spec = registry.get(call.name)
    if spec is None:
        return _rejected(call, Reason.UNKNOWN_TOOL, started, "no such tool")
    if context.allowed_tools is not None and spec.name not in context.allowed_tools:
        return _rejected(call, Reason.POLICY_VIOLATION, started, "not available in this mode")

    try:
        arguments = parse_arguments(call.arguments)
    except ArgumentError as exc:
        return _rejected(call, Reason.MALFORMED_ARGUMENTS, started, str(exc))

    violations = validate_value(spec.parameters, arguments)
    if violations:
        return _rejected(call, Reason.SCHEMA_VIOLATION, started, *(str(v) for v in violations))

    if not await _allowed(spec, arguments, context):
        return _rejected(call, Reason.UNAUTHORIZED, started, "not permitted")

    try:
        result = await asyncio.wait_for(
            spec.execute(arguments, context), timeout=spec.timeout_ms / 1000
        )
    except TimeoutError:
        return _rejected(call, Reason.TIMEOUT, started, "the tool took too long")
    except Exception as exc:  # whatever the tool raised stays on the server
        return _rejected(call, Reason.EXECUTION_ERROR, started, type(exc).__name__)

    if not isinstance(result, dict):
        return _rejected(call, Reason.RESULT_SHAPE, started, "the result is not an object")
    try:
        content = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return _rejected(call, Reason.RESULT_SHAPE, started, "the result is not plain JSON")
    size = len(content)  # json.dumps escapes non-ASCII, so characters are bytes here
    if size > spec.max_result_bytes:
        return _rejected(
            call, Reason.RESULT_TOO_LARGE, started, f"over {spec.max_result_bytes} bytes"
        )
    if spec.result_schema is not None:
        bad = validate_value(spec.result_schema, json.loads(content), "result")
        if bad:
            return _rejected(call, Reason.RESULT_SHAPE, started, *(str(v) for v in bad))
    return ToolOutcome(
        call=call,
        ok=True,
        content=content,
        duration_ms=(time.monotonic() - started) * 1000,
        result_bytes=size,
    )
