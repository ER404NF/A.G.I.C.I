"""The tool registry (M10.12, M10.13): what the model may ask for, versioned, read only.

A tool is a deterministic application capability with a strict parameter schema, a time bound, a
result-size cap and the permissions it needs. Registration refuses what M10 must never offer: the
names M10.12 lists as "not present" (orders, cash, risk limits, web, shell, Python, SQL), anything
that is not read only, a schema outside the validator's subset, and a tool that takes a resource id
(``instrument_id``, ``filing_id`` ...) without a way to check that the user may see that resource.

``schema_sha256`` is computed here from the schema, never supplied, and the registry's own
``fingerprint`` covers every tool's name, version, risk class, bounds and schema, so a run can
record exactly which tool set it used (M10.57).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from trading_platform.assistant.providers.base import ToolDeclaration
from trading_platform.assistant.tools.schema import check_schema
from trading_platform.assistant.workspace import WorkspaceSnapshot

READ_ONLY = "READ_ONLY"
MAX_TIMEOUT_MS = 10_000
MAX_RESULT_BYTES = 1_000_000
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_PERMISSION = re.compile(r"[a-z][a-z0-9_.:]{0,63}")

# M10.12: the tools that must never exist in this milestone
FORBIDDEN_TOOL_NAMES = frozenset(
    {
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
)

# M10.12: the read-only tools of registry v1 (each is added with its own packet)
V1_TOOL_NAMES = (
    "get_active_workspace",
    "get_chart_snapshot",
    "get_visible_bars",
    "get_indicator_values",
    "get_drawing_objects",
    "get_instrument_profile",
    "get_fundamentals",
    "get_financial_statement",
    "get_filing_list",
    "get_filing_chunks",
    "compare_filings",
    "get_news_events",
    "get_event_sources",
    "get_scheduled_events",
    "search_internal_evidence",
)


@dataclass(frozen=True)
class Principal:
    """Who the assistant is acting for: the signed-in user and what that user may do."""

    user_id: uuid.UUID
    permissions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ToolContext:
    """What a tool run may know: the user, the application's clock, and the mode it runs in.

    ``allowed_tools`` narrows the registry for this turn (point-in-time mode, M10.26, switches off
    anything that could see "now"); ``as_of`` is that point in time. A tool never reads the clock
    itself.
    """

    principal: Principal
    now: datetime
    as_of: datetime | None = None
    allowed_tools: frozenset[str] | None = None
    # what the user is looking at, built by the server from a claim (``assistant/workspace.py``)
    workspace: WorkspaceSnapshot | None = None

    def __post_init__(self) -> None:
        for name in ("now", "as_of"):
            moment = getattr(self, name)
            if moment is not None and moment.tzinfo is None:
                raise ValueError(f"{name} must include a time zone")


ToolExecutor = Callable[[Mapping[str, Any], ToolContext], Awaitable[Mapping[str, Any]]]
ToolAuthorizer = Callable[[Mapping[str, Any], ToolContext], Awaitable[bool]]


def schema_sha256(schema: Mapping[str, Any]) -> str:
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ToolCapability:
    """M10.13: what the registry records about a tool."""

    name: str
    version: str
    risk_class: str
    read_only: bool
    timeout_ms: int
    max_result_bytes: int
    required_permissions: tuple[str, ...]
    schema_sha256: str


def _asks_for_a_resource(schema: Mapping[str, Any]) -> bool:
    """Whether a parameter schema names a resource (``instrument_id``, ``filing_ids``, ...)."""

    for name, sub in schema.get("properties", {}).items():
        if name.endswith(("_id", "_ids")) or _asks_for_a_resource(sub):
            return True
    items = schema.get("items")
    return isinstance(items, dict) and _asks_for_a_resource(items)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    description: str
    parameters: Mapping[str, Any]
    execute: ToolExecutor
    timeout_ms: int
    max_result_bytes: int
    required_permissions: tuple[str, ...] = ()
    authorize: ToolAuthorizer | None = None
    result_schema: Mapping[str, Any] | None = None
    risk_class: str = READ_ONLY
    read_only: bool = True
    # M10.26-M10.27: a tool is unavailable in point-in-time mode unless it says it honours ``as_of``
    # (the tool layer, not prompt wording, keeps the future out), so the safe default is False
    honors_as_of: bool = False

    def __post_init__(self) -> None:
        if _NAME.fullmatch(self.name) is None:
            raise ValueError(f"tool name {self.name!r} is lower_snake_case, at most 64 characters")
        if self.name in FORBIDDEN_TOOL_NAMES:
            raise ValueError(f"{self.name!r} is a tool M10 must never offer")
        if _VERSION.fullmatch(self.version) is None:
            raise ValueError(f"tool {self.name!r}: version is major.minor.patch")
        if not self.description.strip():
            raise ValueError(f"tool {self.name!r} needs a description")
        if self.risk_class != READ_ONLY or self.read_only is not True:
            raise ValueError(f"tool {self.name!r}: M10 offers read-only tools only")
        if not 1 <= self.timeout_ms <= MAX_TIMEOUT_MS:
            raise ValueError(f"tool {self.name!r}: timeout_ms is 1 to {MAX_TIMEOUT_MS}")
        if not 1 <= self.max_result_bytes <= MAX_RESULT_BYTES:
            raise ValueError(f"tool {self.name!r}: max_result_bytes is 1 to {MAX_RESULT_BYTES}")
        for permission in self.required_permissions:
            if _PERMISSION.fullmatch(permission) is None:
                raise ValueError(f"tool {self.name!r}: {permission!r} is not a permission name")
        if len(set(self.required_permissions)) != len(self.required_permissions):
            raise ValueError(f"tool {self.name!r}: permissions are unique")
        if self.parameters.get("type") != "object":
            raise ValueError(f"tool {self.name!r}: the parameters are an object schema")
        check_schema(self.parameters, f"{self.name}.parameters")
        if self.result_schema is not None:
            if self.result_schema.get("type") != "object":
                raise ValueError(f"tool {self.name!r}: the result is an object schema")
            check_schema(self.result_schema, f"{self.name}.result")
        if _asks_for_a_resource(self.parameters) and self.authorize is None:
            raise ValueError(
                f"tool {self.name!r} takes a resource id, so it must say how the user's access "
                "to that resource is checked (authorize)"
            )

    @property
    def capability(self) -> ToolCapability:
        return ToolCapability(
            name=self.name,
            version=self.version,
            risk_class=self.risk_class,
            read_only=self.read_only,
            timeout_ms=self.timeout_ms,
            max_result_bytes=self.max_result_bytes,
            required_permissions=self.required_permissions,
            schema_sha256=schema_sha256(self.parameters),
        )

    def declaration(self) -> ToolDeclaration:
        return ToolDeclaration(self.name, self.description, self.parameters)


@dataclass
class ToolRegistry:
    """The tools of one registry version. Names are unique; the model can name nothing else."""

    version: str
    _tools: dict[str, ToolSpec] = field(default_factory=dict)

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"tool {spec.name!r} is already registered")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def available(
        self, *, as_of: datetime | None, allowed: frozenset[str] | None
    ) -> frozenset[str]:
        """The tools a turn may use: registered, in ``allowed`` if given and, in point-in-time
        mode, only those that honour ``as_of``."""

        return frozenset(
            name
            for name, spec in self._tools.items()
            if (allowed is None or name in allowed) and (as_of is None or spec.honors_as_of)
        )

    def declarations(self, allowed: frozenset[str] | None = None) -> tuple[ToolDeclaration, ...]:
        """What the model is offered, in a stable order, narrowed to ``allowed`` when given."""

        return tuple(
            self._tools[name].declaration()
            for name in self.names
            if allowed is None or name in allowed
        )

    @property
    def fingerprint(self) -> str:
        """A hash of the whole tool set, to record with a run (M10.57)."""

        rows = [
            [
                c.name,
                c.version,
                c.timeout_ms,
                c.max_result_bytes,
                list(c.required_permissions),
                c.schema_sha256,
                self._tools[c.name].honors_as_of,
            ]
            for c in (self._tools[name].capability for name in self.names)
        ]
        canonical = json.dumps([self.version, rows], separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
