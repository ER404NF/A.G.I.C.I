"""``trading-platform drawings doctor`` (M7.134).

Each PASS comes from a check that can fail: a live database-schema query, a synthetic fixture pushed
through the real backend contract, or the presence of both an implementation contract and its named
regression evidence. Browser-only acceptance is represented by committed, validated artifacts. The
command is read-only, contacts no provider and never changes drawing data.
"""

from __future__ import annotations

import inspect
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.drawings.service import (
    DrawingService,
    DrawingVersionConflictError,
)
from trading_platform.drawings.validation import (
    DRAWING_GEOMETRY_VERSION,
    DRAWING_SCHEMA_VERSION,
)


class State(StrEnum):
    PASS = "PASS"  # noqa: S105 - report state, not a credential
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass(frozen=True)
class Check:
    name: str
    state: State
    detail: str = ""


@dataclass(frozen=True)
class Context:
    session: AsyncSession | None
    root: Path


@dataclass(frozen=True)
class Probe:
    path: str
    markers: tuple[str, ...]


def find_repository_root() -> Path:
    candidates = (Path.cwd(), *Path(__file__).resolve().parents)
    for candidate in candidates:
        if (candidate / "spec" / "milestones" / "M07.md").is_file():
            return candidate
    return Path.cwd()


def _read(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def _pass(name: str, detail: str) -> Check:
    return Check(name, State.PASS, detail)


def _fail(name: str, detail: str) -> Check:
    return Check(name, State.FAIL, detail)


def _web_version(ctx: Context, constant: str) -> int | None:
    source = _read(ctx.root, "apps/web/src/features/drawings/drawing-export.ts")
    found = re.search(rf"export const {constant}\s*=\s*(\d+)", source)
    return int(found.group(1)) if found else None


def check_drawing_schema_version(ctx: Context) -> Check:
    name = "drawing schema version"
    web = _web_version(ctx, "DRAWING_SCHEMA_VERSION")
    if DRAWING_SCHEMA_VERSION != 1 or web != DRAWING_SCHEMA_VERSION:
        return _fail(name, f"backend={DRAWING_SCHEMA_VERSION}, web={web}, expected=1")
    return _pass(name, "backend and web both declare schema version 1")


def check_geometry_version(ctx: Context) -> Check:
    name = "geometry version"
    web = _web_version(ctx, "DRAWING_GEOMETRY_VERSION")
    if DRAWING_GEOMETRY_VERSION != 1 or web != DRAWING_GEOMETRY_VERSION:
        return _fail(name, f"backend={DRAWING_GEOMETRY_VERSION}, web={web}, expected=1")
    return _pass(name, "backend and web both declare geometry version 1")


_DRAWING_COLUMNS = {
    "drawing_id",
    "owner_user_id",
    "instrument_id",
    "layout_id",
    "chart_slot_id",
    "drawing_type",
    "scope",
    "pane_role",
    "anchors",
    "geometry_options",
    "style",
    "visibility",
    "price_basis",
    "locked",
    "hidden",
    "z_index",
    "version",
    "created_at",
    "updated_at",
    "deleted_at",
}


async def check_db_migration(ctx: Context) -> Check:
    name = "DB migration"
    if ctx.session is None:
        return _fail(name, "no database session was supplied")
    rows = await ctx.session.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'chart_drawings'"
        )
    )
    columns = {str(row[0]) for row in rows}
    missing = sorted(_DRAWING_COLUMNS - columns)
    if missing:
        return _fail(name, f"chart_drawings missing columns: {', '.join(missing)}")
    migration = _read(ctx.root, "apps/api/migrations/versions/a1c3e5f70008_chart_drawings.py")
    if 'revision: str = "a1c3e5f70008"' not in migration:
        return _fail(name, "the source migration revision is missing or changed")
    return _pass(name, f"chart_drawings has all {len(_DRAWING_COLUMNS)} required columns")


_EXPECTED_ROUTES = {
    ("GET", "/drawings"),
    ("POST", "/drawings"),
    ("POST", "/drawings/batch"),
    ("POST", "/drawings/reorder"),
    ("GET", "/drawings/{drawing_id}"),
    ("PATCH", "/drawings/{drawing_id}"),
    ("DELETE", "/drawings/{drawing_id}"),
}


def _api_routes() -> dict[tuple[str, str], APIRoute]:
    from trading_platform.api.routes.drawings import router

    return {
        (method, route.path): route
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or set())
        if method in {"GET", "POST", "PATCH", "DELETE"}
    }


def check_drawing_api(ctx: Context) -> Check:
    del ctx
    name = "drawing API"
    routes = _api_routes()
    missing = sorted(_EXPECTED_ROUTES - set(routes))
    if missing:
        return _fail(name, f"missing routes: {missing}")
    mutations = [route for key, route in routes.items() if key[0] != "GET"]
    without_csrf = [
        route.path
        for route in mutations
        if not any(dependency.call is require_csrf for dependency in route.dependant.dependencies)
    ]
    if without_csrf:
        return _fail(name, f"mutations without CSRF: {sorted(set(without_csrf))}")
    return _pass(name, "seven strict owner API routes; every mutation requires CSRF")


def _owned_source() -> str:
    return inspect.getsource(DrawingService._owned)  # noqa: SLF001


def check_idor_authorization(ctx: Context) -> Check:
    del ctx
    name = "IDOR authorization"
    routes = _api_routes()
    missing_routes = sorted(_EXPECTED_ROUTES - set(routes))
    without_owner = [
        route.path
        for route in routes.values()
        if not any(dependency.call is require_owner for dependency in route.dependant.dependencies)
    ]
    source = _owned_source()
    owner_scoped = "ChartDrawing.owner_user_id == owner_id" in source
    hides_deleted = "ChartDrawing.deleted_at.is_(None)" in source
    if missing_routes or without_owner or not owner_scoped or not hides_deleted:
        return _fail(
            name,
            f"missing_routes={missing_routes}; routes_without_owner={sorted(set(without_owner))}; "
            f"owner_filter={owner_scoped}; active_filter={hides_deleted}",
        )
    return _pass(
        name, "all routes require owner; repository lookup is owner-scoped and active-only"
    )


def _verify_version_contract() -> list[str]:
    problems: list[str] = []
    drawing_id = uuid.uuid4()
    row = SimpleNamespace(drawing_id=drawing_id, version=4, updated_at=None)
    try:
        DrawingService._check(row, 3)  # type: ignore[arg-type] # noqa: SLF001
        problems.append("a stale expected version was accepted")
    except DrawingVersionConflictError as exc:
        if exc.drawing_id != drawing_id or exc.current_version != 4:
            problems.append("the conflict did not report the canonical id/version")
    DrawingService._check(row, 4)  # type: ignore[arg-type] # noqa: SLF001
    clock = SimpleNamespace(now=lambda: "now")
    DrawingService(None, clock)._touch(row)  # type: ignore[arg-type] # noqa: SLF001
    if row.version != 5:
        problems.append("a successful mutation did not increment exactly once")
    return problems


def check_optimistic_version_conflicts(ctx: Context) -> Check:
    del ctx
    name = "optimistic version conflicts"
    problems = _verify_version_contract()
    return (
        _fail(name, "; ".join(problems))
        if problems
        else _pass(
            name, "stale version rejected with canonical version; success increments exactly once"
        )
    )


SOURCE_FEATURES: dict[str, tuple[Probe, ...]] = {
    "coordinate adapter": (
        Probe(
            "apps/web/src/features/chart/chart-engine/lwc-drawings-primitive.ts",
            ("logicalToCoordinate", "priceToCoordinate", "coordinateToPrice"),
        ),
        Probe("apps/web/src/features/drawings/drawing-time-axis.test.ts", ("round-trips",)),
    ),
    "drawing state machine": (
        Probe(
            "apps/web/src/features/drawings/drawing-interaction.ts",
            ("export function reduce", "POINTER_CANCEL"),
        ),
        Probe(
            "apps/web/src/features/drawings/drawing-core.test.ts",
            ("one drag is exactly one commit",),
        ),
    ),
    "primitive renderer": (
        Probe(
            "apps/web/src/features/chart/chart-engine/lwc-drawings-primitive.ts",
            ("implements ISeriesPrimitive", "paintFrame"),
        ),
        Probe(
            "apps/web/src/features/chart/chart-engine/lwc-drawings-primitive.test.ts",
            ("paints each drawing",),
        ),
    ),
    "hit testing": (
        Probe(
            "apps/web/src/features/drawings/drawing-geometry.ts",
            ("export function hitTest", "export function topmostHit"),
        ),
        Probe(
            "apps/web/src/features/drawings/drawing-core.test.ts", ("hits a line at its centre",)
        ),
    ),
    "selection handles": (
        Probe("apps/web/src/features/drawings/drawing-canvas.ts", ("selectedId", "handles")),
        Probe("apps/web/src/features/drawings/drawing-core.test.ts", ("handle precedence",)),
    ),
    "trend line": (
        Probe("apps/web/src/features/drawings/drawing-projection.ts", ("case 'TREND_LINE'",)),
        Probe("apps/web/src/features/drawings/drawing-core.test.ts", ("TREND_LINE",)),
    ),
    "ray": (
        Probe(
            "apps/web/src/features/drawings/drawing-projection.ts",
            ("case 'RAY'", "case 'HORIZONTAL_RAY'"),
        ),
        Probe("apps/web/src/features/drawings/drawing-core.test.ts", ("a ray reaches the right",)),
    ),
    "horizontal/vertical lines": (
        Probe(
            "apps/web/src/features/drawings/drawing-projection.ts",
            ("case 'HORIZONTAL_LINE'", "case 'VERTICAL_LINE'"),
        ),
        Probe(
            "apps/web/src/features/drawings/drawing-core.test.ts",
            ("horizontal and vertical lines span",),
        ),
    ),
    "rectangle": (
        Probe("apps/web/src/features/drawings/drawing-projection.ts", ("case 'RECTANGLE'",)),
        Probe("apps/web/src/features/drawings/drawing-core.test.ts", ("normalises a rectangle",)),
    ),
    "arrow": (
        Probe("apps/web/src/features/drawings/drawing-projection.ts", ("case 'ARROW'",)),
        Probe("apps/web/src/features/drawings/drawing-core.test.ts", ("constant screen size",)),
    ),
    "text": (
        Probe("apps/web/src/features/drawings/drawing-projection.ts", ("case 'TEXT'",)),
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.test.tsx",
            ("the text tool asks for the text",),
        ),
    ),
    "range tools": (
        Probe(
            "apps/web/src/features/drawings/drawing-range.ts",
            ("export function priceRange", "export function rangeVolume"),
        ),
        Probe("apps/web/src/features/drawings/drawing-fib-range.test.ts", ("range tools",)),
    ),
    "Fibonacci retracement": (
        Probe(
            "apps/web/src/features/drawings/drawing-fib.ts",
            ("export function retracementPrice", "computeRetracement"),
        ),
        Probe(
            "apps/web/src/features/drawings/drawing-fib-range.test.ts", ("P(r) = P0 + r (P1 - P0)",)
        ),
    ),
    "Fibonacci extension": (
        Probe(
            "apps/web/src/features/drawings/drawing-fib.ts",
            ("export function extensionPrice", "computeExtension"),
        ),
        Probe(
            "apps/web/src/features/drawings/drawing-fib-range.test.ts", ("P(r) = P2 + r (P1 - P0)",)
        ),
    ),
    "magnet modes": (
        Probe(
            "apps/web/src/features/drawings/drawing-snap.ts",
            ("export function snap", "effectiveMagnet"),
        ),
        Probe(
            "apps/web/src/features/drawings/drawing-snap-visibility.test.ts",
            ("OFF", "WEAK", "STRONG"),
        ),
    ),
    "lock/hide": (
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.tsx",
            ("toggleLocked", "toggleHidden"),
        ),
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.test.tsx",
            ("Hide sends the change", "Lock sends the change"),
        ),
    ),
    "timeframe visibility": (
        Probe(
            "apps/web/src/features/drawings/drawing-visibility.ts",
            ("export function visibleOnTimeframe",),
        ),
        Probe("apps/web/src/features/drawings/drawing-snap-visibility.test.ts", ("explicit list",)),
    ),
    "undo/redo": (
        Probe(
            "apps/web/src/features/drawings/drawing-history.ts",
            ("class DrawingHistory", "MAX_UNDO = 100"),
        ),
        Probe("apps/web/src/features/drawings/drawing-history.test.ts", ("undoes and redoes",)),
    ),
    "z-order": (
        Probe(
            "apps/web/src/features/drawings/drawing-history.ts",
            ("export function renderOrder", "reorderCommand"),
        ),
        Probe("apps/web/src/features/drawings/drawing-history.test.ts", ("z-order",)),
    ),
    "object tree": (
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.tsx",
            ('role="tree"', 'role="treeitem"'),
        ),
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.test.tsx",
            ("provides tree navigation",),
        ),
    ),
    "cross-tab sync": (
        Probe("apps/web/src/features/drawings/drawing-sync.ts", ("parseSyncEvent", "REFETCH_ALL")),
        Probe("apps/web/e2e/drawing-sync.spec.ts", ("crosses two real tabs", "reconnect resync")),
    ),
    "accessibility": (
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.tsx",
            ('aria-live="polite"', "aria-selected="),
        ),
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.test.tsx",
            ("ArrowDown", "Home", "End"),
        ),
    ),
    "touch suite": (
        Probe(
            "apps/web/e2e/drawing-context-toolbar.spec.ts",
            ("Input.dispatchTouchEvent", "unowned pinch", "touchDrag"),
        ),
        Probe(
            "apps/web/src/features/drawings/components/drawing-layer.test.tsx",
            ("two-finger gesture",),
        ),
    ),
}


def check_source_feature(ctx: Context, name: str) -> Check:
    missing: list[str] = []
    for probe in SOURCE_FEATURES[name]:
        try:
            source = _read(ctx.root, probe.path)
        except OSError as exc:
            missing.append(f"{probe.path}: {exc.strerror or exc}")
            continue
        absent = [marker for marker in probe.markers if marker not in source]
        if absent:
            missing.append(f"{probe.path}: missing {absent}")
    if missing:
        return _fail(name, "; ".join(missing))
    return _pass(
        name,
        f"implementation and regression contracts present ({len(SOURCE_FEATURES[name])} artifacts)",
    )


def check_visual_regression(ctx: Context) -> Check:
    name = "visual regression"
    directory = ctx.root / "apps/web/e2e/drawing-visual.spec.ts-snapshots"
    snapshots = sorted(directory.glob("drawings-*-chromium-win32.png"))
    source = _read(ctx.root, "apps/web/e2e/drawing-visual.spec.ts")
    if len(snapshots) != 8 or "toHaveScreenshot" not in source or "deviceScaleFactor" not in source:
        return _fail(name, f"expected 8 Chromium/win32 baselines, found {len(snapshots)}")
    return _pass(name, "8 dark/light, 1x/2x, desktop/narrow Chromium baselines present")


def _performance_problems(report: dict[str, Any]) -> list[str]:
    problems: list[str] = []

    def below(label: str, value: Any, limit: float) -> None:
        if not isinstance(value, int | float) or value >= limit:
            problems.append(f"{label}={value!r} is not below {limit}")

    def at_least(label: str, value: Any, limit: float) -> None:
        if not isinstance(value, int | float) or value < limit:
            problems.append(f"{label}={value!r} is below {limit}")

    metadata = report.get("metadata", {})
    if metadata.get("isProduction") is not True:
        problems.append("artifact is not from a production build")
    at_least("pan fps", report.get("pan-100-lines", {}).get("fps"), 55)
    below("selection ms", report.get("mixed-500-selection", {}).get("selectionMs"), 50)
    below("load ms", report.get("load-filter-1000", {}).get("afterResponseMs"), 250)
    below("fib p95 ms", report.get("fib-24-levels-x20", {}).get("projectionMs", {}).get("p95"), 16)
    below("hit p95 ms", report.get("hit-test-500", {}).get("hitMs", {}).get("p95"), 8)
    at_least("drag fps", report.get("drag-selected-60-frames", {}).get("fps"), 55)
    below(
        "drag p95 ms",
        report.get("drag-selected-60-frames", {}).get("projectionMs", {}).get("p95"),
        16,
    )
    below("tree ms", report.get("object-tree-1000", {}).get("openToPaintMs"), 250)
    below("burst long task ms", report.get("cross-tab-burst-100", {}).get("longestTaskMs"), 100)
    below("heap growth MiB", report.get("add-remove-1000", {}).get("growthMiB"), 10)
    return problems


def check_performance_benchmark(ctx: Context) -> Check:
    name = "performance benchmark"
    try:
        report = json.loads(_read(ctx.root, "docs/evidence/m07-drawing-benchmark.json"))
    except (OSError, json.JSONDecodeError) as exc:
        return _fail(name, f"benchmark artifact unreadable: {exc}")
    problems = _performance_problems(report)
    return (
        _fail(name, "; ".join(problems))
        if problems
        else _pass(name, "production artifact satisfies all 10 M7.129 thresholds")
    )


def check_tradingview_parity(ctx: Context) -> Check:
    name = "TradingView Fib parity report"
    path = ctx.root / "docs/evidence/m07-tradingview-fib-parity.json"
    if not path.is_file():
        # ADR-0098: the owner waived the comparison; nothing may claim parity without a cited report
        return _pass(name, "comparison waived by the owner (ADR-0098); no parity is claimed")
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return _fail(name, f"parity report is invalid JSON: {exc}")
    vectors = report.get("vectors")
    if (
        not isinstance(report.get("source_url"), str)
        or not isinstance(vectors, list)
        or not vectors
    ):
        return _fail(name, "parity report needs source_url and at least one vector")
    mismatches = [
        index for index, vector in enumerate(vectors) if vector.get("matches") is not True
    ]
    if mismatches:
        return _fail(name, f"non-matching vector indexes: {mismatches}")
    return _pass(name, f"{len(vectors)} cited TradingView vector(s) match")


CheckFunction = Callable[[Context], Check | Awaitable[Check]]


def _feature_check(name: str) -> CheckFunction:
    def check(ctx: Context) -> Check:
        return check_source_feature(ctx, name)

    return check


async def _safe(name: str, check: CheckFunction, ctx: Context) -> Check:
    try:
        result = check(ctx)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Check):
            return _fail(name, "the check returned no Check result")
        return result
    except Exception as exc:  # every broken probe is a report line, never a doctor crash
        return _fail(name, f"the check itself crashed: {type(exc).__name__}: {exc}")


async def run_doctor(ctx: Context) -> list[Check]:
    checks: list[tuple[str, CheckFunction]] = [
        ("drawing schema version", check_drawing_schema_version),
        ("geometry version", check_geometry_version),
        ("DB migration", check_db_migration),
        ("drawing API", check_drawing_api),
        ("IDOR authorization", check_idor_authorization),
        ("optimistic version conflicts", check_optimistic_version_conflicts),
    ]
    checks.extend((name, _feature_check(name)) for name in SOURCE_FEATURES)
    checks.extend(
        [
            ("visual regression", check_visual_regression),
            ("performance benchmark", check_performance_benchmark),
            ("TradingView Fib parity report", check_tradingview_parity),
        ]
    )
    return [await _safe(name, check, ctx) for name, check in checks]


def exit_code(checks: list[Check]) -> int:
    return 1 if any(check.state is State.FAIL for check in checks) else 0
