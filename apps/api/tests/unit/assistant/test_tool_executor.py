"""M10.8/M10.9/M10.11: running a tool call the model asked for, fail closed.

The path is fixed: the tool must exist and be allowed, the arguments must parse strictly and satisfy
the schema, the user must be permitted, the tool runs under a time bound and its result must be an
object within its size cap and shape. Any failure is TOOL_CALL_REJECTED with a reason, the tool is
never run on guessed arguments, and nothing the tool raised or the model supplied is echoed back.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from trading_platform.assistant.providers.base import ToolCall
from trading_platform.assistant.tools.executor import (
    MAX_ARGUMENT_BYTES,
    MAX_ARGUMENT_DEPTH,
    REJECTED,
    ArgumentError,
    Reason,
    parse_arguments,
    rejection_content,
    run_tool_call,
)
from trading_platform.assistant.tools.registry import (
    Principal,
    ToolContext,
    ToolRegistry,
    ToolSpec,
)

NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
USER = uuid.uuid4()
INSTRUMENT = "123e4567-e89b-12d3-a456-426614174000"
CANARY = "SECRET-INJECTED-TEXT-42"


def context(*permissions: str, allowed: frozenset[str] | None = None) -> ToolContext:
    return ToolContext(Principal(USER, frozenset(permissions)), NOW, allowed_tools=allowed)


class Calls:
    """Records every execution so a test can prove a tool was (or was not) run."""

    def __init__(self) -> None:
        self.runs: list[tuple[Mapping[str, Any], ToolContext]] = []


def build(calls: Calls) -> ToolRegistry:
    async def echo(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
        calls.runs.append((arguments, ctx))
        return {"echo": arguments["text"], "n": 1}

    async def bars(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
        calls.runs.append((arguments, ctx))
        return {"instrument": arguments["instrument_id"]}

    async def mine(arguments: Mapping[str, Any], ctx: ToolContext) -> bool:
        return arguments["instrument_id"] == INSTRUMENT

    async def secret(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
        calls.runs.append((arguments, ctx))
        return {"ok": True}

    async def slow(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
        calls.runs.append((arguments, ctx))
        await asyncio.sleep(5)
        return {"late": True}

    async def explode(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
        calls.runs.append((arguments, ctx))
        raise RuntimeError(f"database password is {CANARY}")

    def returns(value: Any):  # type: ignore[no-untyped-def]
        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            calls.runs.append((arguments, ctx))
            return value

        return run

    text = {
        "type": "object",
        "properties": {"text": {"type": "string", "maxLength": 50}},
        "required": ["text"],
        "additionalProperties": False,
    }
    nothing = {"type": "object", "properties": {}, "additionalProperties": False}
    by_instrument = {
        "type": "object",
        "properties": {"instrument_id": {"type": "string", "format": "uuid"}},
        "required": ["instrument_id"],
        "additionalProperties": False,
    }

    def tool(name: str, params: dict[str, Any], run: Any, **over: Any) -> ToolSpec:
        fields: dict[str, Any] = {
            "name": name,
            "version": "1.0.0",
            "description": f"{name} tool.",
            "parameters": params,
            "execute": run,
            "timeout_ms": 1000,
            "max_result_bytes": 200,
        }
        return ToolSpec(**{**fields, **over})

    registry = ToolRegistry("test")
    for spec in (
        tool("echo", text, echo),
        tool("bars", by_instrument, bars, authorize=mine),
        tool("secret", nothing, secret, required_permissions=("admin.read",)),
        tool("slow", nothing, slow, timeout_ms=50),
        tool("explode", nothing, explode),
        tool("not_an_object", nothing, returns(["a"])),
        tool("not_json", nothing, returns({"a": {1, 2}})),
        tool("nan", nothing, returns({"a": float("nan")})),
        tool("big", nothing, returns({"a": "x" * 300})),
        tool(
            "shaped",
            nothing,
            returns({"a": "no"}),
            result_schema={
                "type": "object",
                "properties": {"a": {"type": "integer"}},
                "required": ["a"],
                "additionalProperties": False,
            },
        ),
        tool(
            "good_shape",
            nothing,
            returns({"a": 1}),
            result_schema={
                "type": "object",
                "properties": {"a": {"type": "integer"}},
                "required": ["a"],
                "additionalProperties": False,
            },
        ),
    ):
        registry.register(spec)
    return registry


def call(name: str, arguments: str = "{}", call_id: str = "c1") -> ToolCall:
    return ToolCall(call_id, name, arguments)


async def go(name: str, arguments: str = "{}", ctx: ToolContext | None = None) -> tuple[Any, Calls]:
    calls = Calls()
    outcome = await run_tool_call(build(calls), call(name, arguments), ctx or context())
    return outcome, calls


def rejected(outcome: Any, reason: Reason) -> dict[str, Any]:
    assert outcome.ok is False and outcome.reason is reason
    body = json.loads(outcome.content)
    assert body["error"] == REJECTED and body["reason"] == reason.value
    return body  # type: ignore[no-any-return]


# -- parsing the arguments ----------------------------------------------------------------------
class TestParseArguments:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("{}", {}),
            ('{"a": 1}', {"a": 1}),
            ('  {"a": [1, 2]}  ', {"a": [1, 2]}),
            ('{"a": {"b": null}}', {"a": {"b": None}}),
            ('{"a": 1.5, "b": -2}', {"a": 1.5, "b": -2}),
        ],
    )
    def test_one_json_object_is_accepted(self, raw: str, expected: dict[str, Any]) -> None:
        assert parse_arguments(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "   ",
            "{",
            "}",
            "[]",
            "[1]",
            '"text"',
            "null",
            "1",
            "true",
            "{'a': 1}",
            '{"a": 1,}',
            '{"a": 1} trailing',
            '{"a": 1}{"b": 2}',
            "{a: 1}",
            '{"a": NaN}',
            '{"a": Infinity}',
            '{"a": -Infinity}',
            '{"a": 1e999}',
            '{"a": -1e999}',
        ],
    )
    def test_anything_else_is_refused_not_repaired(self, raw: str) -> None:
        with pytest.raises(ArgumentError):
            parse_arguments(raw)

    def test_a_repeated_name_is_refused(self) -> None:
        with pytest.raises(ArgumentError, match="repeated"):
            parse_arguments('{"a": 1, "a": 2}')

    def test_a_repeated_name_deep_inside_is_refused_too(self) -> None:
        with pytest.raises(ArgumentError, match="repeated"):
            parse_arguments('{"a": {"b": 1, "b": 2}}')

    def test_the_bounds_are_the_ones_documented(self) -> None:
        assert (MAX_ARGUMENT_BYTES, MAX_ARGUMENT_DEPTH) == (16384, 8)

    def test_the_size_bound(self) -> None:
        pad = 16384 - len('{"a": ""}')
        parse_arguments('{"a": "' + "x" * pad + '"}')  # exactly at the bound
        with pytest.raises(ArgumentError, match="too large"):
            parse_arguments('{"a": "' + "x" * (pad + 1) + '"}')

    def test_the_size_is_in_bytes_not_characters(self) -> None:
        with pytest.raises(ArgumentError, match="too large"):
            parse_arguments('{"a": "' + "é" * (MAX_ARGUMENT_BYTES // 2) + '"}')

    def test_the_depth_bound(self) -> None:
        def nest(levels: int) -> str:
            return '{"a": ' * (levels - 1) + "{}" + "}" * (levels - 1)

        parse_arguments(nest(8))
        with pytest.raises(ArgumentError, match="deeply"):
            parse_arguments(nest(9))

    def test_a_list_counts_as_a_level(self) -> None:
        deep = '{"a": ' + "[" * MAX_ARGUMENT_DEPTH + "]" * MAX_ARGUMENT_DEPTH + "}"
        with pytest.raises(ArgumentError, match="deeply"):
            parse_arguments(deep)

    def test_absurd_nesting_is_refused_without_crashing(self) -> None:
        with pytest.raises(ArgumentError):
            parse_arguments("[" * 5000)
        with pytest.raises(ArgumentError):
            parse_arguments('{"a": ' * 3000)


# -- the path -----------------------------------------------------------------------------------
class TestSuccess:
    async def test_a_good_call_runs_and_returns_canonical_json(self) -> None:
        outcome, calls = await go("echo", '{"text": "hi"}')
        assert outcome.ok is True and outcome.reason is None
        assert outcome.content == '{"echo":"hi","n":1}'  # sorted keys, no spaces
        assert outcome.result_bytes == len(outcome.content) and outcome.duration_ms >= 0
        assert outcome.call.id == "c1"
        ((arguments, ctx),) = calls.runs
        assert arguments == {"text": "hi"} and ctx.principal.user_id == USER

    async def test_a_results_keys_come_back_sorted(self) -> None:
        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            return {"b": 1, "a": {"z": 1, "y": 2}}

        none = {"type": "object", "properties": {}, "additionalProperties": False}
        registry = ToolRegistry("t")
        registry.register(ToolSpec("t", "1.0.0", "d", none, run, 1000, 200))
        outcome = await run_tool_call(registry, call("t"), context())
        assert outcome.content == '{"a":{"y":2,"z":1},"b":1}'

    async def test_a_non_ascii_result_is_counted_as_it_is_sent(self) -> None:
        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            return {"a": "é" * 40}  # each é is sent as a six-character escape

        none = {"type": "object", "properties": {}, "additionalProperties": False}
        registry = ToolRegistry("t")
        registry.register(ToolSpec("t", "1.0.0", "d", none, run, 1000, 200))
        outcome = await run_tool_call(registry, call("t"), context())
        assert outcome.reason is Reason.RESULT_TOO_LARGE  # 40 * 6 + 8 = 248 bytes

    async def test_a_result_that_matches_its_declared_shape_passes(self) -> None:
        outcome, _ = await go("good_shape")
        assert outcome.ok and json.loads(outcome.content) == {"a": 1}

    @pytest.mark.parametrize(("padding", "ok"), [(191, True), (192, True), (193, False)])
    async def test_the_result_cap_is_inclusive(self, padding: int, ok: bool) -> None:
        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            return {"a": "x" * padding}  # {"a":"..."} is eight characters longer than the padding

        none = {"type": "object", "properties": {}, "additionalProperties": False}
        registry = ToolRegistry("t")
        registry.register(ToolSpec("t", "1.0.0", "d", none, run, 1000, 200))
        outcome = await run_tool_call(registry, call("t"), context())
        assert outcome.ok is ok
        if ok:
            assert outcome.result_bytes == padding + 8
        else:
            assert outcome.reason is Reason.RESULT_TOO_LARGE

    async def test_a_call_may_use_the_resource_it_is_allowed_to_see(self) -> None:
        outcome, calls = await go("bars", json.dumps({"instrument_id": INSTRUMENT}))
        assert outcome.ok and json.loads(outcome.content) == {"instrument": INSTRUMENT}
        assert len(calls.runs) == 1

    async def test_permissions_the_user_holds_allow_the_tool(self) -> None:
        outcome, _ = await go("secret", ctx=context("admin.read", "other"))
        assert outcome.ok


class TestUnknownAndPolicy:
    @pytest.mark.parametrize("name", ["nope", "place_order", "Echo", "echo ", "", "execute_sql"])
    async def test_an_unknown_tool_is_rejected_and_not_echoed(self, name: str) -> None:
        calls = Calls()
        outcome = await run_tool_call(build(calls), ToolCall("c", name or "x", "{}"), context())
        if name:
            body = rejected(outcome, Reason.UNKNOWN_TOOL)
            assert body["details"] == ["no such tool"] and name not in outcome.content
        assert calls.runs == []

    async def test_a_tool_outside_this_turns_allowed_set_is_a_policy_violation(self) -> None:
        outcome, calls = await go("echo", '{"text": "x"}', context(allowed=frozenset({"bars"})))
        rejected(outcome, Reason.POLICY_VIOLATION)
        assert calls.runs == []

    async def test_an_empty_allowed_set_allows_nothing(self) -> None:
        outcome, calls = await go("echo", '{"text": "x"}', context(allowed=frozenset()))
        rejected(outcome, Reason.POLICY_VIOLATION)
        assert calls.runs == []

    async def test_no_allowed_set_means_every_registered_tool(self) -> None:
        outcome, _ = await go("echo", '{"text": "x"}', context(allowed=None))
        assert outcome.ok

    async def test_unknown_is_checked_before_policy(self) -> None:
        outcome, _ = await go("ghost", "{}", context(allowed=frozenset()))
        rejected(outcome, Reason.UNKNOWN_TOOL)


class TestArgumentsAndSchema:
    @pytest.mark.parametrize(
        "raw", ["", "{", "[]", "{'text': 'x'}", '{"text": NaN}', '{"text": "a", "text": "b"}']
    )
    async def test_malformed_arguments_never_reach_the_tool(self, raw: str) -> None:
        outcome, calls = await go("echo", raw)
        rejected(outcome, Reason.MALFORMED_ARGUMENTS)
        assert calls.runs == []

    async def test_a_missing_required_field(self) -> None:
        outcome, calls = await go("echo", "{}")
        body = rejected(outcome, Reason.SCHEMA_VIOLATION)
        assert body["details"] == ["arguments.text: is required"] and calls.runs == []

    async def test_an_unexpected_field(self) -> None:
        outcome, calls = await go("echo", '{"text": "x", "extra": 1}')
        body = rejected(outcome, Reason.SCHEMA_VIOLATION)
        assert body["details"] == ["arguments.extra: is not an allowed field"]
        assert calls.runs == []

    async def test_a_wrong_type_and_an_out_of_range_value(self) -> None:
        for raw, detail in (
            ('{"text": 5}', "arguments.text: must be of type string"),
            ('{"text": "' + "x" * 51 + '"}', "arguments.text: is longer than 50 characters"),
        ):
            outcome, calls = await go("echo", raw)
            assert rejected(outcome, Reason.SCHEMA_VIOLATION)["details"] == [detail]
            assert calls.runs == []

    async def test_a_malformed_identifier(self) -> None:
        outcome, calls = await go("bars", '{"instrument_id": "AAPL"}')
        body = rejected(outcome, Reason.SCHEMA_VIOLATION)
        assert body["details"] == ["arguments.instrument_id: is not a valid uuid"]
        assert calls.runs == []

    async def test_what_the_model_supplied_is_never_echoed(self) -> None:
        outcome, _ = await go("echo", json.dumps({"text": 5, CANARY: CANARY}))
        assert CANARY not in outcome.content and all(CANARY not in d for d in outcome.details)
        outcome, _ = await go("echo", '{"text": "ok", "' + "q" * 70 + '": 1}')
        assert "q" * 70 not in outcome.content


class TestAuthorization:
    async def test_a_missing_permission_stops_the_call_before_the_tool(self) -> None:
        outcome, calls = await go("secret", ctx=context("other"))
        body = rejected(outcome, Reason.UNAUTHORIZED)
        assert body["details"] == ["not permitted"] and calls.runs == []

    async def test_no_permissions_at_all(self) -> None:
        outcome, calls = await go("secret")
        rejected(outcome, Reason.UNAUTHORIZED)
        assert calls.runs == []

    async def test_a_resource_the_user_may_not_see(self) -> None:
        other = "223e4567-e89b-12d3-a456-426614174000"
        outcome, calls = await go("bars", json.dumps({"instrument_id": other}))
        rejected(outcome, Reason.UNAUTHORIZED)
        assert calls.runs == [] and other not in outcome.content

    @pytest.mark.parametrize("verdict", [None, 1, "yes", [True], object()])
    async def test_only_a_real_true_authorizes(self, verdict: Any) -> None:
        calls = Calls()

        async def maybe(arguments: Mapping[str, Any], ctx: ToolContext) -> Any:
            return verdict

        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            calls.runs.append((arguments, ctx))
            return {}

        registry = ToolRegistry("t")
        params = {
            "type": "object",
            "properties": {"issuer_id": {"type": "string"}},
            "additionalProperties": False,
        }
        registry.register(ToolSpec("t", "1.0.0", "d", params, run, 1000, 100, authorize=maybe))
        outcome = await run_tool_call(registry, call("t", '{"issuer_id": "x"}'), context())
        rejected(outcome, Reason.UNAUTHORIZED)
        assert calls.runs == []

    async def test_an_authorizer_that_raises_said_no(self) -> None:
        calls = Calls()

        async def broken(arguments: Mapping[str, Any], ctx: ToolContext) -> bool:
            raise RuntimeError(CANARY)

        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            calls.runs.append((arguments, ctx))
            return {}

        registry = ToolRegistry("t")
        params = {
            "type": "object",
            "properties": {"issuer_id": {"type": "string"}},
            "additionalProperties": False,
        }
        registry.register(ToolSpec("t", "1.0.0", "d", params, run, 1000, 100, authorize=broken))
        outcome = await run_tool_call(registry, call("t", '{"issuer_id": "x"}'), context())
        rejected(outcome, Reason.UNAUTHORIZED)
        assert calls.runs == [] and CANARY not in outcome.content

    async def test_an_authorizer_that_hangs_said_no(self) -> None:
        calls = Calls()

        async def hang(arguments: Mapping[str, Any], ctx: ToolContext) -> bool:
            await asyncio.sleep(5)
            return True

        async def run(arguments: Mapping[str, Any], ctx: ToolContext) -> Mapping[str, Any]:
            calls.runs.append((arguments, ctx))
            return {}

        registry = ToolRegistry("t")
        params = {
            "type": "object",
            "properties": {"issuer_id": {"type": "string"}},
            "additionalProperties": False,
        }
        registry.register(ToolSpec("t", "1.0.0", "d", params, run, 50, 100, authorize=hang))
        outcome = await run_tool_call(registry, call("t", '{"issuer_id": "x"}'), context())
        rejected(outcome, Reason.UNAUTHORIZED)
        assert calls.runs == []

    async def test_the_check_order_is_schema_then_permission_then_resource(self) -> None:
        # a call that is wrong in every way is reported as the earliest failure
        outcome, _ = await go("secret", '{"x": 1}', context())
        rejected(outcome, Reason.SCHEMA_VIOLATION)


class TestRunning:
    async def test_a_slow_tool_is_cut_off(self) -> None:
        outcome, calls = await go("slow")
        body = rejected(outcome, Reason.TIMEOUT)
        assert body["details"] == ["the tool took too long"] and len(calls.runs) == 1
        assert outcome.duration_ms < 2000

    async def test_a_tool_that_raises_is_rejected_and_its_message_stays_on_the_server(self) -> None:
        outcome, _ = await go("explode")
        body = rejected(outcome, Reason.EXECUTION_ERROR)
        assert body["details"] == ["RuntimeError"]
        assert CANARY not in outcome.content and CANARY not in "".join(outcome.details)

    async def test_stopping_the_run_is_not_swallowed(self) -> None:
        calls = Calls()
        task = asyncio.create_task(run_tool_call(build(calls), call("slow"), context()))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


class TestResults:
    async def test_a_result_that_is_not_an_object(self) -> None:
        outcome, _ = await go("not_an_object")
        assert rejected(outcome, Reason.RESULT_SHAPE)["details"] == ["the result is not an object"]

    async def test_a_result_that_is_not_plain_json(self) -> None:
        outcome, _ = await go("not_json")
        assert rejected(outcome, Reason.RESULT_SHAPE)["details"] == ["the result is not plain JSON"]

    async def test_nan_in_a_result_is_not_plain_json(self) -> None:
        outcome, _ = await go("nan")
        rejected(outcome, Reason.RESULT_SHAPE)

    async def test_a_result_over_its_cap_is_cut_not_truncated(self) -> None:
        outcome, _ = await go("big")
        body = rejected(outcome, Reason.RESULT_TOO_LARGE)
        assert body["details"] == ["over 200 bytes"] and "xxx" not in outcome.content

    async def test_a_result_that_breaks_its_declared_shape(self) -> None:
        outcome, _ = await go("shaped")
        body = rejected(outcome, Reason.RESULT_SHAPE)
        assert body["details"] == ["result.a: must be of type integer"]


class TestRejectionContent:
    def test_it_is_a_small_json_object(self) -> None:
        assert (
            rejection_content(Reason.TIMEOUT) == '{"error":"TOOL_CALL_REJECTED","reason":"TIMEOUT"}'
        )
        assert json.loads(rejection_content(Reason.SCHEMA_VIOLATION, ("a: b", "c: d"))) == {
            "error": "TOOL_CALL_REJECTED",
            "reason": "SCHEMA_VIOLATION",
            "details": ["a: b", "c: d"],
        }

    def test_the_reasons_are_the_closed_list_of_the_spec(self) -> None:
        assert {r.value for r in Reason} == {
            "UNKNOWN_TOOL",
            "POLICY_VIOLATION",
            "MALFORMED_ARGUMENTS",
            "SCHEMA_VIOLATION",
            "UNAUTHORIZED",
            "TIMEOUT",
            "EXECUTION_ERROR",
            "RESULT_TOO_LARGE",
            "RESULT_SHAPE",
        }
