"""The assembled tool registry (M10.12, M10.13): what the model is offered, and what it is not."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from trading_platform.assistant import permissions
from trading_platform.assistant.tools.assembly import (
    REGISTRY_VERSION,
    UNAVAILABLE_V1_TOOLS,
    build_registry,
)
from trading_platform.assistant.tools.registry import (
    FORBIDDEN_TOOL_NAMES,
    V1_TOOL_NAMES,
    ToolRegistry,
)

BUILT = (
    "get_active_workspace",
    "get_chart_snapshot",
    "get_drawing_objects",
    "get_event_sources",
    "get_filing_list",
    "get_fundamentals",
    "get_indicator_values",
    "get_instrument_profile",
    "get_news_events",
    "get_scheduled_events",
    "get_visible_bars",
)


def make() -> ToolRegistry:
    # nothing here opens a connection: the factories are only called when a tool runs
    sessions = async_sessionmaker(create_async_engine("postgresql+psycopg://user:x@localhost/none"))
    return build_registry(sessions, lambda session: None)  # type: ignore[arg-type,return-value]


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    return make()


def test_the_registry_offers_exactly_the_eleven_tools_that_can_be_built(
    registry: ToolRegistry,
) -> None:
    assert registry.names == BUILT
    assert registry.version == REGISTRY_VERSION == "1.0.0"


def test_every_v1_tool_is_either_offered_or_named_with_the_reason_it_is_not(
    registry: ToolRegistry,
) -> None:
    assert set(registry.names) | set(UNAVAILABLE_V1_TOOLS) == set(V1_TOOL_NAMES)
    assert not set(registry.names) & set(UNAVAILABLE_V1_TOOLS)
    assert sorted(UNAVAILABLE_V1_TOOLS) == [
        "compare_filings",
        "get_filing_chunks",
        "get_financial_statement",
        "search_internal_evidence",
    ]
    for name, reason in UNAVAILABLE_V1_TOOLS.items():
        assert len(reason) > 20, name


def test_nothing_the_spec_forbids_is_offered(registry: ToolRegistry) -> None:
    assert not set(registry.names) & set(FORBIDDEN_TOOL_NAMES)
    for name in registry.names:
        spec = registry.get(name)
        assert spec is not None and spec.read_only and spec.risk_class == "READ_ONLY"


def test_only_tools_that_name_no_resource_go_without_an_authorizer(registry: ToolRegistry) -> None:
    unchecked = sorted(n for n in registry.names if registry.get(n).authorize is None)  # type: ignore[union-attr]
    assert unchecked == ["get_active_workspace", "get_chart_snapshot", "get_scheduled_events"]


def test_the_owner_may_use_every_tool(registry: ToolRegistry) -> None:
    for name in registry.names:
        needed = set(registry.get(name).required_permissions)  # type: ignore[union-attr]
        assert needed <= permissions.OWNER_PERMISSIONS, name


def test_a_replay_loses_only_the_tool_that_cannot_honour_a_point_in_time(
    registry: ToolRegistry,
) -> None:
    replay = registry.available(as_of=datetime(2026, 1, 1, tzinfo=UTC), allowed=None)
    assert set(registry.names) - replay == {"get_instrument_profile"}
    assert registry.available(as_of=None, allowed=None) == frozenset(registry.names)


def test_a_turn_can_narrow_the_registry_but_never_widen_it(registry: ToolRegistry) -> None:
    some = frozenset({"get_visible_bars", "place_order", "get_news_events"})
    assert registry.available(as_of=None, allowed=some) == {"get_visible_bars", "get_news_events"}


def test_the_declarations_are_complete_stable_and_small(registry: ToolRegistry) -> None:
    declarations = registry.declarations()
    assert [d.name for d in declarations] == list(BUILT)
    assert all(d.description.strip() for d in declarations)
    size = sum(len(json.dumps(d.parameters)) + len(d.description) for d in declarations)
    assert size < 14_000  # the schemas are part of every request's token budget (M10.32)


def test_the_fingerprint_is_the_same_for_the_same_tools_and_changes_with_them(
    registry: ToolRegistry,
) -> None:
    assert make().fingerprint == registry.fingerprint
    partial = ToolRegistry(REGISTRY_VERSION)
    for name in BUILT[:-1]:
        spec = registry.get(name)
        assert spec is not None
        partial.register(spec)
    assert partial.fingerprint != registry.fingerprint


def test_a_tool_cannot_be_registered_twice(registry: ToolRegistry) -> None:
    spec = registry.get("get_visible_bars")
    assert spec is not None
    with pytest.raises(ValueError, match="already registered"):
        registry.register(spec)
