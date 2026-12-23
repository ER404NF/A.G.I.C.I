"""Read-only 24-line M06 indicator doctor (M6.348)."""

from __future__ import annotations

import inspect
import math
import uuid
from collections.abc import Awaitable, Callable, Hashable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from importlib import import_module
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.indicators import kernels
from trading_platform.indicators.documentation import (
    generated_documents,
    render_parity_report,
)
from trading_platform.indicators.engine import compute
from trading_platform.indicators.incremental import IncrementalIndicator, RecomputeKind
from trading_platform.indicators.layout_models import (
    ChartIndicatorInstance,
    ChartIndicatorLayout,
)
from trading_platform.indicators.registry import (
    ALGORITHMS,
    INDICATOR_DOCUMENTATION,
    BarColumns,
    registry_build_id,
)
from trading_platform.indicators.rendering import RENDERING
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.indicators.versions import (
    ENGINE_VERSION,
    NUMERIC_TYPE,
    CompatibilityProfile,
)
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar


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


def find_repository_root() -> Path:
    for candidate in (Path.cwd(), *Path(__file__).resolve().parents):
        if (candidate / "spec" / "milestones" / "M06.md").is_file():
            return candidate
    return Path.cwd()


def _pass(name: str, detail: str) -> Check:
    return Check(name, State.PASS, detail)


def _warn(name: str, detail: str) -> Check:
    return Check(name, State.WARN, detail)


def _fail(name: str, detail: str) -> Check:
    return Check(name, State.FAIL, detail)


def _spec(indicator_id: str) -> IndicatorSpec:
    definition = ALGORITHMS[indicator_id]
    return IndicatorSpec(
        indicator_id,
        definition.version,
        {},
        None,
        60,
        "ALL_PROVIDER",
        "RAW",
    )


def _columns(count: int = 100) -> BarColumns:
    close = [100.0 + index * 0.13 + ((index % 7) - 3) * 0.17 for index in range(count)]
    open_ = [close[0], *close[:-1]]
    return BarColumns(
        open=open_,
        high=[max(o, c) + 0.6 for o, c in zip(open_, close, strict=True)],
        low=[min(o, c) - 0.6 for o, c in zip(open_, close, strict=True)],
        close=close,
        volume=[1000.0 + index * 3.0 for index in range(count)],
        anchors=[index // 25 for index in range(count)],
    )


_START_NS = 1_700_000_040 * NS_PER_SECOND
_MINUTE_NS = 60 * NS_PER_SECOND
_INSTRUMENT = uuid.UUID(int=1)


def _bars(count: int = 100) -> list[MarketBar]:
    columns = _columns(count)
    volume = columns.volume
    if volume is None:
        raise RuntimeError("doctor fixture unexpectedly has no volume")
    return [
        MarketBar(
            instrument_id=_INSTRUMENT,
            provider_id="doctor",
            feed_id="fixture",
            quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
            timeframe_seconds=60,
            bar_start_ns=_START_NS + index * _MINUTE_NS,
            bar_end_ns=_START_NS + (index + 1) * _MINUTE_NS,
            open=Decimal(str(columns.open[index])),
            high=Decimal(str(columns.high[index])),
            low=Decimal(str(columns.low[index])),
            close=Decimal(str(columns.close[index])),
            volume=Decimal(str(volume[index])),
            vwap=None,
            trade_count=None,
            adjustment_mode=AdjustmentMode.RAW,
            aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
            session_kind=SessionKind.REGULAR,
            revision=1,
            settlement_state=BarSettlementState.SETTLED_BY_POLICY,
            received_at_ns=_START_NS,
            last_observed_at_ns=_START_NS,
        )
        for index in range(count)
    ]


def _anchors(bars: Sequence[MarketBar]) -> Sequence[Hashable]:
    return [(bar.bar_start_ns - _START_NS) // (25 * _MINUTE_NS) for bar in bars]


def _all_outputs_valid(indicator_id: str) -> bool:
    result = compute(_spec(indicator_id), _columns())
    if set(result.outputs) != set(ALGORITHMS[indicator_id].outputs):
        return False
    return all(
        any(value is not None and math.isfinite(value) for value in series.values)
        for series in result.outputs.values()
    )


def check_indicator_registry(ctx: Context) -> Check:
    name = "indicator registry"
    expected = {
        "sma",
        "ema",
        "wma",
        "rma",
        "rsi",
        "macd",
        "bb",
        "atr",
        "natr",
        "stoch",
        "vwap",
        "dmi",
        "roc",
        "obv",
        "vwma",
    }
    if set(ALGORITHMS) != expected:
        return _fail(name, f"ids={sorted(ALGORITHMS)}")
    if set(INDICATOR_DOCUMENTATION) != expected or set(RENDERING) != expected:
        return _fail(name, "catalog or rendering metadata does not cover the registry")
    if len(registry_build_id()) != 32:
        return _fail(name, "registry build id is not the 32-character contract checksum")
    documents = generated_documents()
    stale = [
        path
        for path, body in documents.items()
        if not (ctx.root / path).is_file() or (ctx.root / path).read_text(encoding="utf-8") != body
    ]
    if stale:
        return _fail(name, "generated registry documentation is stale")
    return _pass(name, f"15 definitions; build {registry_build_id()}")


def check_indicator_engine_version(ctx: Context) -> Check:
    del ctx
    name = "indicator engine version"
    result = compute(_spec("sma"), _columns(12))
    if ENGINE_VERSION != "1" or NUMERIC_TYPE != "float64":
        return _fail(name, f"engine={ENGINE_VERSION}, numeric={NUMERIC_TYPE}")
    if result.engine_version != ENGINE_VERSION or result.numeric_type != NUMERIC_TYPE:
        return _fail(name, "calculation metadata disagrees with the frozen version module")
    return _pass(name, f"engine {ENGINE_VERSION}; {NUMERIC_TYPE}")


def check_platform_profile(ctx: Context) -> Check:
    del ctx
    name = "PLATFORM_V1 compatibility profile"
    if not all(CompatibilityProfile.PLATFORM_V1 in item.profiles for item in ALGORITHMS.values()):
        return _fail(name, "one or more algorithms omit PLATFORM_V1")
    if any(
        CompatibilityProfile.TRADINGVIEW_V6_REFERENCE in item.profiles
        for item in ALGORITHMS.values()
    ):
        return _fail(name, "unverified TradingView profile was enabled")
    return _pass(name, "default on all 15 algorithms; TradingView profile remains refused")


def check_source_transforms(ctx: Context) -> Check:
    del ctx
    name = "source transforms"
    open_, high, low, close = [1.0], [5.0], [3.0], [4.0]
    expected = {
        kernels.IndicatorSource.OPEN: 1.0,
        kernels.IndicatorSource.HIGH: 5.0,
        kernels.IndicatorSource.LOW: 3.0,
        kernels.IndicatorSource.CLOSE: 4.0,
        kernels.IndicatorSource.HL2: 4.0,
        kernels.IndicatorSource.HLC3: 4.0,
        kernels.IndicatorSource.OHLC4: 3.25,
    }
    actual = {
        source: kernels.price_source(source, open_, high, low, close)[0] for source in expected
    }
    if actual != expected:
        return _fail(name, f"expected={expected}, actual={actual}")
    return _pass(name, "OPEN/HIGH/LOW/CLOSE/HL2/HLC3/OHLC4")


def check_moving_averages(ctx: Context) -> Check:
    del ctx
    name = "SMA/EMA/WMA/RMA"
    values = [1.0, 2.0, 3.0]
    actual = (
        kernels.sma(values, 3)[-1],
        kernels.ema(values, 3)[-1],
        kernels.wma(values, 3)[-1],
        kernels.rma(values, 3)[-1],
    )
    expected = (2.0, 2.0, 14.0 / 6.0, 2.0)
    if not all(
        math.isclose(a or 0.0, b, abs_tol=1e-12) for a, b in zip(actual, expected, strict=True)
    ):
        return _fail(name, f"expected={expected}, actual={actual}")
    return _pass(name, "known three-value fixture")


def check_rsi(ctx: Context) -> Check:
    del ctx
    values = kernels.rsi([float(i) for i in range(20)], 14)
    return (
        _pass("RSI", "rising fixture reaches 100 after Wilder warm-up")
        if values[14] == 100.0
        else _fail("RSI", f"expected 100 at index 14, got {values[14]}")
    )


def check_macd(ctx: Context) -> Check:
    del ctx
    result = kernels.macd(_columns().close)
    valid = [
        (line, signal, histogram)
        for line, signal, histogram in zip(
            result.macd, result.signal, result.histogram, strict=True
        )
        if line is not None and signal is not None and histogram is not None
    ]
    if not valid or not all(math.isclose(a - b, c, abs_tol=1e-12) for a, b, c in valid):
        return _fail("MACD", "histogram is not line minus signal")
    return _pass("MACD", f"{len(valid)} valid line/signal/histogram points")


def check_bollinger(ctx: Context) -> Check:
    del ctx
    result = kernels.bollinger([1.0, 2.0, 3.0], 3, 1.0)
    deviation = math.sqrt(2.0 / 3.0)
    expected = (2.0 + deviation, 2.0, 2.0 - deviation)
    actual = (result.upper[-1], result.basis[-1], result.lower[-1])
    if not all(
        math.isclose(a or 0.0, b, abs_tol=1e-12) for a, b in zip(actual, expected, strict=True)
    ):
        return _fail("Bollinger Bands population stddev", f"expected={expected}, actual={actual}")
    return _pass("Bollinger Bands population stddev", "ddof=0 known fixture")


def check_atr(ctx: Context) -> Check:
    del ctx
    result = kernels.atr([10.0, 21.0, 22.0], [8.0, 19.0, 20.0], [9.0, 20.0, 21.0], 1)
    if result != [None, 12.0, 2.0]:
        return _fail("ATR", f"overnight-gap fixture returned {result}")
    return _pass("ATR", "true range includes previous-close gap")


def check_stochastic(ctx: Context) -> Check:
    del ctx
    result = kernels.stochastic([3.0, 4.0, 5.0], [1.0, 2.0, 3.0], [2.0, 3.0, 4.0], 3, 1, 1)
    if result.k[-1] != 75.0 or result.d[-1] != 75.0:
        return _fail("Stochastic", f"expected K/D 75, got {result.k[-1]}/{result.d[-1]}")
    return _pass("Stochastic", "known rolling-range fixture")


def check_vwap(ctx: Context) -> Check:
    del ctx
    result = kernels.vwap(
        [10.0, 20.0, 30.0],
        [10.0, 20.0, 30.0],
        [10.0, 20.0, 30.0],
        [1.0, 3.0, 2.0],
        ["a", "a", "b"],
    ).values
    if result != [10.0, 17.5, 30.0]:
        return _fail("VWAP", f"anchor-reset fixture returned {result}")
    return _pass("VWAP", "weighted accumulation resets on the anchor id")


def _registered_formula(name: str, indicator_id: str) -> Check:
    if not _all_outputs_valid(indicator_id):
        return _fail(name, f"{indicator_id} did not produce every finite output")
    return _pass(name, f"{indicator_id} defaults produce all registered outputs")


def check_dmi(ctx: Context) -> Check:
    del ctx
    return _registered_formula("DMI/ADX", "dmi")


def check_roc(ctx: Context) -> Check:
    del ctx
    result = kernels.roc([100.0, 110.0], 1).values
    correct = result[0] is None and result[1] is not None and math.isclose(result[1], 10.0)
    return (
        _pass("ROC", "one-period fixture returns 10 percent")
        if correct
        else _fail("ROC", f"expected [None, 10.0], got {result}")
    )


def check_obv(ctx: Context) -> Check:
    del ctx
    result = kernels.obv([10.0, 11.0, 10.0, 10.0], [5.0, 7.0, 3.0, 9.0])
    return (
        _pass("OBV", "PLATFORM_V1 zero seed and signed-volume path")
        if result == [0.0, 7.0, 4.0, 4.0]
        else _fail("OBV", f"expected [0, 7, 4, 4], got {result}")
    )


def check_vwma(ctx: Context) -> Check:
    del ctx
    return _registered_formula("VWMA optional", "vwma")


def check_natr(ctx: Context) -> Check:
    del ctx
    return _registered_formula("NATR optional", "natr")


def _same_outputs(
    left: dict[str, kernels.StatefulSeries], right: dict[str, kernels.StatefulSeries]
) -> bool:
    if left.keys() != right.keys():
        return False
    for name in left:
        if left[name].states != right[name].states:
            return False
        for a, b in zip(left[name].values, right[name].values, strict=True):
            if a is None or b is None:
                if a is not b:
                    return False
            elif not math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12):
                return False
    return True


def check_batch_incremental_parity(ctx: Context) -> Check:
    del ctx
    name = "batch/incremental parity suite"
    bars = _bars()
    failed: list[str] = []
    for indicator_id in ALGORITHMS:
        batch = IncrementalIndicator(_spec(indicator_id), anchors=_anchors)
        batch.seed(bars)
        live = IncrementalIndicator(_spec(indicator_id), anchors=_anchors)
        live.seed(bars[:40])
        for bar in bars[40:]:
            live.append(bar)
        if not _same_outputs(batch.snapshot(), live.snapshot()):
            failed.append(indicator_id)
    if failed:
        return _fail(name, f"mismatch: {failed}")
    return _pass(name, "all 15 algorithms agree over 100 bars")


def check_revision_planner(ctx: Context) -> Check:
    del ctx
    name = "revision planner"
    bars = _bars()
    plans: dict[str, RecomputeKind] = {}
    for indicator_id in ("sma", "rsi", "vwap"):
        live = IncrementalIndicator(_spec(indicator_id), anchors=_anchors)
        live.seed(bars)
        revised = replace(
            bars[60],
            close=bars[60].close + Decimal("1"),
            high=bars[60].high + Decimal("1"),
            revision=2,
        )
        plans[indicator_id] = live.revise(revised).kind
    expected = {
        "sma": RecomputeKind.FINITE_SUFFIX,
        "rsi": RecomputeKind.FULL_HISTORY,
        "vwap": RecomputeKind.ANCHOR,
    }
    if plans != expected:
        return _fail(name, f"expected={expected}, actual={plans}")
    return _pass(name, "finite, recursive and anchored revisions classified")


def check_gap_quality(ctx: Context) -> Check:
    del ctx
    name = "gap-quality propagation"
    original = _bars(50)
    bars = [*original[:20], *original[21:]]
    gap = [(original[20].bar_start_ns, original[20].bar_end_ns)]
    live = IncrementalIndicator(_spec("sma"), gaps=gap)
    live.seed(bars)
    tainted = [index for index, point in enumerate(live.points()) if point.gap_taint]
    if tainted != list(range(20, 28)):
        return _fail(name, f"expected indexes 20-27, got {tainted}")
    return _pass(name, "finite-window taint spans exactly eight dependent values")


_LAYOUT_COLUMNS = {
    "chart_indicator_layouts": {
        "layout_id",
        "owner_user_id",
        "name",
        "is_default",
        "version",
        "created_at",
        "updated_at",
        "archived_at",
    },
    "chart_indicator_instances": {
        "instance_id",
        "layout_id",
        "indicator_id",
        "parameters",
        "style",
        "pane_order",
        "visible",
        "collapsed",
        "created_at",
        "updated_at",
    },
}


async def check_layout_schema_api(ctx: Context) -> Check:
    name = "layout schema/API"
    model_columns = {
        ChartIndicatorLayout.__tablename__: set(ChartIndicatorLayout.__table__.columns.keys()),
        ChartIndicatorInstance.__tablename__: set(ChartIndicatorInstance.__table__.columns.keys()),
    }
    if model_columns != _LAYOUT_COLUMNS:
        return _fail(name, f"ORM columns differ: {model_columns}")
    from trading_platform.api.routes.indicator_layouts import router

    operations = {
        (method, getattr(route, "path", ""))
        for route in router.routes
        for method in getattr(route, "methods", ())
    }
    required_operations = {
        ("GET", "/chart-indicator-layouts"),
        ("POST", "/chart-indicator-layouts"),
        ("GET", "/chart-indicator-layouts/{layout_id}"),
        ("PATCH", "/chart-indicator-layouts/{layout_id}"),
        ("POST", "/chart-indicator-layouts/{layout_id}/archive"),
        ("POST", "/chart-indicator-layouts/{layout_id}/instances"),
        ("PATCH", "/chart-indicator-layouts/{layout_id}/instances/{instance_id}"),
        ("DELETE", "/chart-indicator-layouts/{layout_id}/instances/{instance_id}"),
        ("POST", "/chart-indicator-layouts/{layout_id}/reorder"),
    }
    if not required_operations.issubset(operations):
        return _fail(name, f"missing API operations: {sorted(required_operations - operations)}")
    if ctx.session is None:
        return _fail(name, "no database session was supplied")
    result = await ctx.session.execute(
        text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name IN ('chart_indicator_layouts', 'chart_indicator_instances')"
        )
    )
    actual: dict[str, set[str]] = {table: set() for table in _LAYOUT_COLUMNS}
    for table, column in result:
        actual[str(table)].add(str(column))
    if actual != _LAYOUT_COLUMNS:
        return _fail(name, f"database columns differ: {actual}")
    return _pass(name, "migrated owner/versioned layouts and nine API operations")


def _read(ctx: Context, relative: str) -> str:
    return (ctx.root / relative).read_text(encoding="utf-8")


def check_renderer_bridge(ctx: Context) -> Check:
    name = "M5 indicator renderer bridge"
    if set(RENDERING) != set(ALGORITHMS):
        return _fail(name, "backend rendering metadata is incomplete")
    for indicator_id, rendering in RENDERING.items():
        outputs = set(ALGORITHMS[indicator_id].outputs)
        if any(plot.output_key not in outputs for plot in rendering.plots):
            return _fail(name, f"{indicator_id} plots an unknown output")
    source = _read(ctx, "apps/web/src/features/chart/chart-engine/chart-indicators.ts")
    needed = ("buildIndicatorLayer", "pane_policy", "plotDescriptors", "referenceLines")
    missing = [marker for marker in needed if marker not in source]
    if missing:
        return _fail(name, f"web bridge missing {missing}")
    return _pass(name, "15 backend rendering contracts feed the chart-layer builder")


def check_app_ws_protocol(ctx: Context) -> Check:
    name = "indicator app-WS protocol"
    from trading_platform.api import market_ws

    if "/ws/market-data" not in {getattr(route, "path", "") for route in market_ws.router.routes}:
        return _fail(name, "market-data WebSocket route is missing")
    backend = _read(ctx, "apps/api/src/trading_platform/indicators/live.py") + _read(
        ctx, "apps/api/src/trading_platform/api/market_ws.py"
    )
    web = _read(ctx, "apps/web/src/api/market-socket.ts")
    markers = (
        "indicator_subscribe",
        "indicator_subscription_ack",
        "indicator_update",
        "indicator_invalidate",
        "indicator_resync",
        "indicator_unsubscribe",
    )
    missing_backend = [marker for marker in markers if marker not in backend]
    missing_web = [marker for marker in markers if marker not in web]
    if missing_backend or missing_web:
        return _fail(name, f"backend missing {missing_backend}; web missing {missing_web}")
    return _pass(name, "one authenticated market-data socket; subscribe/update/invalidate/resync")


def check_talib_environment(ctx: Context) -> Check:
    del ctx
    name = "TA-Lib reference environment configured"
    try:
        numpy = import_module("numpy")
        talib = import_module("talib")
    except ImportError as exc:
        return _warn(name, f"development-only oracle unavailable: {exc}")
    return _pass(name, f"NumPy {numpy.__version__}; TA-Lib {talib.__version__}")


def check_tradingview_report(ctx: Context) -> Check:
    name = "TradingView parity report current"
    path = ctx.root / "docs/generated/indicator-parity.md"
    if not path.is_file():
        return _fail(name, "generated parity report is missing")
    if path.read_text(encoding="utf-8") != render_parity_report():
        return _fail(name, "generated parity report is stale")
    return _warn(name, "report current; equal-input owner export absent, so no parity claim")


Gate = Callable[[Context], Check | Awaitable[Check]]


async def _safe(name: str, gate: Gate, ctx: Context) -> Check:
    try:
        result = gate(ctx)
        if inspect.isawaitable(result):
            return await result
        return result
    except Exception as exc:  # noqa: BLE001 - a doctor reports broken gates instead of crashing
        return _fail(name, f"{type(exc).__name__}: {exc}")


async def run_doctor(ctx: Context) -> list[Check]:
    gates: tuple[tuple[str, Gate], ...] = (
        ("indicator registry", check_indicator_registry),
        ("indicator engine version", check_indicator_engine_version),
        ("PLATFORM_V1 compatibility profile", check_platform_profile),
        ("source transforms", check_source_transforms),
        ("SMA/EMA/WMA/RMA", check_moving_averages),
        ("RSI", check_rsi),
        ("MACD", check_macd),
        ("Bollinger Bands population stddev", check_bollinger),
        ("ATR", check_atr),
        ("Stochastic", check_stochastic),
        ("VWAP", check_vwap),
        ("DMI/ADX", check_dmi),
        ("ROC", check_roc),
        ("OBV", check_obv),
        ("VWMA optional", check_vwma),
        ("NATR optional", check_natr),
        ("batch/incremental parity suite", check_batch_incremental_parity),
        ("revision planner", check_revision_planner),
        ("gap-quality propagation", check_gap_quality),
        ("layout schema/API", check_layout_schema_api),
        ("M5 indicator renderer bridge", check_renderer_bridge),
        ("indicator app-WS protocol", check_app_ws_protocol),
        ("TA-Lib reference environment configured", check_talib_environment),
        ("TradingView parity report current", check_tradingview_report),
    )
    return [await _safe(name, gate, ctx) for name, gate in gates]


def exit_code(checks: Sequence[Check]) -> int:
    return 1 if any(check.state is State.FAIL for check in checks) else 0
