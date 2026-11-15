"""M10.12/M10.13: the tool registry. What cannot be registered (orders, web, SQL, anything that is
not read only, a resource tool with no access check, a schema outside the validator's subset), and
the capability object and fingerprint that make a registry version recordable."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from trading_platform.assistant.tools.registry import (
    FORBIDDEN_TOOL_NAMES,
    MAX_RESULT_BYTES,
    MAX_TIMEOUT_MS,
    V1_TOOL_NAMES,
    Principal,
    ToolContext,
    ToolRegistry,
    ToolSpec,
    schema_sha256,
)
from trading_platform.assistant.tools.schema import UnsupportedSchema

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}
NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


async def run(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
    return {"ok": True}


async def allow(arguments: Mapping[str, Any], context: ToolContext) -> bool:
    return True


def spec(**over: Any) -> ToolSpec:
    fields: dict[str, Any] = {
        "name": "echo",
        "version": "1.0.0",
        "description": "Echo some text.",
        "parameters": SCHEMA,
        "execute": run,
        "timeout_ms": 2000,
        "max_result_bytes": 10_000,
    }
    return ToolSpec(**{**fields, **over})


class TestToolSpec:
    def test_a_read_only_tool_is_accepted(self) -> None:
        tool = spec()
        assert tool.name == "echo" and tool.risk_class == "READ_ONLY" and tool.read_only is True

    @pytest.mark.parametrize("name", ["", "Echo", "echo-tool", "1echo", "echo tool", "e" * 65, "é"])
    def test_a_name_is_lower_snake_case(self, name: str) -> None:
        with pytest.raises(ValueError, match="lower_snake_case"):
            spec(name=name)

    def test_the_longest_name_is_accepted(self) -> None:
        assert spec(name="e" * 64).name == "e" * 64

    @pytest.mark.parametrize("name", sorted(FORBIDDEN_TOOL_NAMES))
    def test_the_tools_m10_must_never_offer_cannot_be_registered(self, name: str) -> None:
        with pytest.raises(ValueError, match="must never offer"):
            spec(name=name)

    def test_the_forbidden_list_is_the_one_the_spec_gives(self) -> None:
        assert FORBIDDEN_TOOL_NAMES == {
            "place_order",
            "cancel_order",
            "modify_order",
            "transfer_cash",
            "change_risk_limits",
            "browse_web",
            "run_shell",
            "execute_python",
            "execute_sql",
        }

    @pytest.mark.parametrize("version", ["", "1", "1.0", "v1.0.0", "1.0.0-beta", "1.0.x"])
    def test_a_version_is_major_minor_patch(self, version: str) -> None:
        with pytest.raises(ValueError, match="major.minor.patch"):
            spec(version=version)

    def test_a_tool_needs_a_description(self) -> None:
        with pytest.raises(ValueError, match="description"):
            spec(description="   ")

    @pytest.mark.parametrize(
        "over", [{"risk_class": "WRITE"}, {"risk_class": "read_only"}, {"read_only": False}]
    )
    def test_only_read_only_tools_exist_in_m10(self, over: dict[str, Any]) -> None:
        with pytest.raises(ValueError, match="read-only"):
            spec(**over)

    @pytest.mark.parametrize("timeout", [0, -1, MAX_TIMEOUT_MS + 1])
    def test_the_timeout_is_bounded(self, timeout: int) -> None:
        with pytest.raises(ValueError, match="timeout_ms"):
            spec(timeout_ms=timeout)

    @pytest.mark.parametrize("timeout", [1, MAX_TIMEOUT_MS])
    def test_the_timeout_boundaries_are_accepted(self, timeout: int) -> None:
        assert spec(timeout_ms=timeout).timeout_ms == timeout

    @pytest.mark.parametrize("size", [0, -1, MAX_RESULT_BYTES + 1])
    def test_the_result_cap_is_bounded(self, size: int) -> None:
        with pytest.raises(ValueError, match="max_result_bytes"):
            spec(max_result_bytes=size)

    @pytest.mark.parametrize("size", [1, MAX_RESULT_BYTES])
    def test_the_result_cap_boundaries_are_accepted(self, size: int) -> None:
        assert spec(max_result_bytes=size).max_result_bytes == size

    @pytest.mark.parametrize("permissions", [("Read",), ("",), ("a b",), ("1a",), ("a", "a")])
    def test_permissions_are_names_and_unique(self, permissions: tuple[str, ...]) -> None:
        with pytest.raises(ValueError, match="permission"):
            spec(required_permissions=permissions)

    def test_permission_names_with_dots_and_colons_are_accepted(self) -> None:
        assert spec(required_permissions=("market_data.read", "ai:use")).required_permissions == (
            "market_data.read",
            "ai:use",
        )

    def test_the_parameters_must_be_an_object_schema(self) -> None:
        with pytest.raises(ValueError, match="object schema"):
            spec(parameters={"type": "string"})

    def test_a_schema_outside_the_validators_subset_is_refused(self) -> None:
        loose = {**SCHEMA, "additionalProperties": True}
        with pytest.raises(UnsupportedSchema, match="additionalProperties"):
            spec(parameters=loose)
        with pytest.raises(UnsupportedSchema, match="not supported"):
            spec(parameters={**SCHEMA, "oneOf": []})

    def test_a_result_schema_is_checked_the_same_way(self) -> None:
        assert spec(result_schema=SCHEMA).result_schema == SCHEMA
        with pytest.raises(ValueError, match="object schema"):
            spec(result_schema={"type": "array", "items": {"type": "string"}})
        with pytest.raises(UnsupportedSchema):
            spec(result_schema={**SCHEMA, "oneOf": []})


class TestResourceTools:
    RESOURCE = {
        "type": "object",
        "properties": {"instrument_id": {"type": "string", "format": "uuid"}},
        "required": ["instrument_id"],
        "additionalProperties": False,
    }

    def test_a_tool_that_names_a_resource_must_check_access_to_it(self) -> None:
        with pytest.raises(ValueError, match="authorize"):
            spec(parameters=self.RESOURCE)
        assert spec(parameters=self.RESOURCE, authorize=allow).authorize is allow

    @pytest.mark.parametrize("name", ["filing_id", "issuer_id", "event_id", "x_id"])
    def test_any_id_parameter_counts(self, name: str) -> None:
        schema = {**self.RESOURCE, "properties": {name: {"type": "string"}}, "required": [name]}
        with pytest.raises(ValueError, match="authorize"):
            spec(parameters=schema)

    def test_a_list_of_ids_counts(self) -> None:
        schema = {
            "type": "object",
            "properties": {"instrument_ids": {"type": "array", "items": {"type": "string"}}},
            "additionalProperties": False,
        }
        with pytest.raises(ValueError, match="authorize"):
            spec(parameters=schema)

    def test_an_id_nested_in_an_object_or_array_of_objects_counts(self) -> None:
        nested = {
            "type": "object",
            "properties": {
                "filter": {
                    "type": "object",
                    "properties": {"issuer_id": {"type": "string"}},
                    "additionalProperties": False,
                }
            },
            "additionalProperties": False,
        }
        in_array = {
            "type": "object",
            "properties": {
                "rows": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"event_id": {"type": "string"}},
                        "additionalProperties": False,
                    },
                }
            },
            "additionalProperties": False,
        }
        for schema in (nested, in_array):
            with pytest.raises(ValueError, match="authorize"):
                spec(parameters=schema)

    def test_a_tool_with_no_ids_needs_no_authorizer(self) -> None:
        assert spec().authorize is None

    def test_a_name_that_only_contains_id_is_not_an_id(self) -> None:
        schema = {
            "type": "object",
            "properties": {"valid": {"type": "string"}, "ideal": {"type": "string"}},
            "additionalProperties": False,
        }
        assert spec(parameters=schema).authorize is None


class TestCapability:
    def test_it_records_what_the_spec_says(self) -> None:
        cap = spec(required_permissions=("a.read",)).capability
        assert (cap.name, cap.version, cap.risk_class, cap.read_only) == (
            "echo",
            "1.0.0",
            "READ_ONLY",
            True,
        )
        assert (cap.timeout_ms, cap.max_result_bytes) == (2000, 10_000)
        assert cap.required_permissions == ("a.read",)
        assert cap.schema_sha256 == schema_sha256(SCHEMA)

    def test_the_hash_is_computed_not_given_and_ignores_key_order(self) -> None:
        reordered = {
            "additionalProperties": False,
            "required": ["text"],
            "properties": {"text": {"type": "string"}},
            "type": "object",
        }
        assert schema_sha256(SCHEMA) == schema_sha256(reordered)
        assert re.fullmatch(r"[0-9a-f]{64}", schema_sha256(SCHEMA))

    def test_the_hash_changes_with_the_schema(self) -> None:
        other = {**SCHEMA, "properties": {"text": {"type": "string", "maxLength": 5}}}
        assert schema_sha256(SCHEMA) != schema_sha256(other)

    def test_the_declaration_given_to_the_model_is_the_name_description_and_schema(self) -> None:
        declaration = spec().declaration()
        assert (declaration.name, declaration.description) == ("echo", "Echo some text.")
        assert dict(declaration.parameters) == SCHEMA


def registry(*specs: ToolSpec) -> ToolRegistry:
    reg = ToolRegistry("2026.10.1")
    for tool in specs:
        reg.register(tool)
    return reg


class TestRegistry:
    def test_names_are_unique(self) -> None:
        with pytest.raises(ValueError, match="already registered"):
            registry(spec(), spec())

    def test_the_model_can_name_only_what_is_registered(self) -> None:
        reg = registry(spec())
        assert reg.get("echo") is not None
        assert reg.get("place_order") is None and reg.get("Echo") is None and reg.get("") is None

    def test_declarations_are_sorted_and_can_be_narrowed(self) -> None:
        reg = registry(spec(name="zeta"), spec(name="alpha"), spec(name="mid"))
        assert reg.names == ("alpha", "mid", "zeta")
        assert [d.name for d in reg.declarations()] == ["alpha", "mid", "zeta"]
        assert [d.name for d in reg.declarations(frozenset({"zeta", "alpha", "nope"}))] == [
            "alpha",
            "zeta",
        ]
        assert reg.declarations(frozenset()) == ()

    def test_the_fingerprint_does_not_depend_on_registration_order(self) -> None:
        a = registry(spec(name="a"), spec(name="b"))
        b = registry(spec(name="b"), spec(name="a"))
        assert a.fingerprint == b.fingerprint and re.fullmatch(r"[0-9a-f]{64}", a.fingerprint)

    @pytest.mark.parametrize(
        "change",
        [
            {"version": "1.0.1"},
            {"timeout_ms": 3000},
            {"max_result_bytes": 20_000},
            {"required_permissions": ("x.read",)},
            {"parameters": {**SCHEMA, "properties": {"text": {"type": "string", "maxLength": 3}}}},
            {"name": "other"},
            {"honors_as_of": True},
        ],
    )
    def test_the_fingerprint_changes_with_any_part_of_a_tool(self, change: dict[str, Any]) -> None:
        assert registry(spec()).fingerprint != registry(spec(**change)).fingerprint

    def test_the_fingerprint_changes_with_the_registry_version_and_membership(self) -> None:
        one = registry(spec())
        assert one.fingerprint != ToolRegistry("2026.10.2", {"echo": spec()}).fingerprint
        assert one.fingerprint != registry(spec(), spec(name="more")).fingerprint

    def test_a_description_change_does_not_change_the_fingerprint(self) -> None:
        a = registry(spec())
        b = registry(spec(description="Different words."))
        assert a.fingerprint == b.fingerprint  # only the contract is fingerprinted, not the prose

    def test_the_v1_list_is_the_fifteen_read_only_tools_of_the_spec(self) -> None:
        assert len(V1_TOOL_NAMES) == 15 and len(set(V1_TOOL_NAMES)) == 15
        assert not set(V1_TOOL_NAMES) & FORBIDDEN_TOOL_NAMES
        assert all(re.fullmatch(r"[a-z][a-z0-9_]*", name) for name in V1_TOOL_NAMES)
        assert "get_visible_bars" in V1_TOOL_NAMES and "search_internal_evidence" in V1_TOOL_NAMES


class TestAvailability:
    def reg(self) -> ToolRegistry:
        return registry(
            spec(name="live_only"),
            spec(name="replayable", honors_as_of=True),
            spec(name="also_replayable", honors_as_of=True),
        )

    def test_a_tool_is_unavailable_in_point_in_time_mode_unless_it_says_it_honours_it(self) -> None:
        assert spec().honors_as_of is False  # the safe default
        assert self.reg().available(as_of=NOW, allowed=None) == {"replayable", "also_replayable"}

    def test_without_a_moment_every_tool_is_available(self) -> None:
        assert self.reg().available(as_of=None, allowed=None) == {
            "live_only",
            "replayable",
            "also_replayable",
        }

    def test_the_callers_allowed_set_narrows_it_and_never_widens_it(self) -> None:
        reg = self.reg()
        assert reg.available(as_of=None, allowed=frozenset({"live_only", "ghost"})) == {"live_only"}
        assert reg.available(as_of=NOW, allowed=frozenset({"live_only", "replayable"})) == {
            "replayable"
        }
        assert reg.available(as_of=NOW, allowed=frozenset()) == frozenset()

    def test_declarations_follow_what_is_available(self) -> None:
        reg = self.reg()
        names = reg.available(as_of=NOW, allowed=None)
        assert [d.name for d in reg.declarations(names)] == ["also_replayable", "replayable"]


class TestContext:
    def test_times_need_a_zone(self) -> None:
        principal = Principal(uuid.uuid4())
        with pytest.raises(ValueError, match="now"):
            ToolContext(principal, datetime(2026, 10, 19))  # noqa: DTZ001
        with pytest.raises(ValueError, match="as_of"):
            ToolContext(principal, NOW, as_of=datetime(2026, 10, 1))  # noqa: DTZ001

    def test_a_principal_has_no_permissions_unless_given(self) -> None:
        assert Principal(uuid.uuid4()).permissions == frozenset()
        context = ToolContext(
            Principal(uuid.uuid4(), frozenset({"a"})), NOW, NOW, frozenset({"echo"})
        )
        assert context.allowed_tools == frozenset({"echo"}) and context.as_of == NOW
