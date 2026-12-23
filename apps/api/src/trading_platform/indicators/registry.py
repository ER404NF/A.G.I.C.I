"""The indicator registry (M6.4-M6.5, M6.17, M6.71-M6.73): every algorithm the engine can run, with
its parameter schema, outputs, warm-up indices, lookback/pre-roll rules and calculation.

Nothing looks an algorithm up by a client-supplied name at runtime except through this static
table. Synonyms (SMMA, Wilder MA) are aliases of ONE algorithm, never a second implementation
(M6.29).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from trading_platform.indicators import kernels
from trading_platform.indicators.kernels import (
    CompatibilityProfile,
    IndicatorParameterError,
    IndicatorSource,
    Series,
    StatefulSeries,
)
from trading_platform.indicators.spec import JsonScalar


class IndicatorCategory(StrEnum):
    OVERLAY = "OVERLAY"
    OSCILLATOR = "OSCILLATOR"
    MOMENTUM_MULTI_SERIES = "MOMENTUM_MULTI_SERIES"
    VOLATILITY = "VOLATILITY"
    TREND_STRENGTH = "TREND_STRENGTH"
    VOLUME_CUMULATIVE = "VOLUME_CUMULATIVE"


class Dependence(StrEnum):
    FINITE_WINDOW = "FINITE_WINDOW"  # exact lookback
    RECURSIVE = "RECURSIVE"  # path dependent: convergence pre-roll or a checkpoint
    CUMULATIVE = "CUMULATIVE"  # needs the anchor or full history


@dataclass(frozen=True)
class ParamDef:
    name: str
    kind: str  # "int" | "float" | "enum"
    default: JsonScalar
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class BarColumns:
    """The canonical bar sequence as float64 columns (the Decimal -> float64 boundary, M6.6)."""

    open: Sequence[float]
    high: Sequence[float]
    low: Sequence[float]
    close: Sequence[float]
    volume: Sequence[float] | None = None
    anchors: Sequence[Hashable] | None = None  # VWAP anchor id per bar, from M4 session data

    def __len__(self) -> int:
        return len(self.close)


Params = Mapping[str, Any]
ComputeFn = Callable[
    [Params, BarColumns, list[float] | None, CompatibilityProfile],
    dict[str, Series | StatefulSeries],
]


@dataclass(frozen=True)
class AlgorithmDefinition:
    indicator_id: str
    label: str
    aliases: tuple[str, ...]
    category: IndicatorCategory
    dependence: Dependence
    version: str
    params: tuple[ParamDef, ...]
    outputs: tuple[str, ...]
    default_source: IndicatorSource | None  # None: the algorithm does not take a source
    needs_volume: bool
    needs_anchors: bool
    profiles: frozenset[CompatibilityProfile]
    first_valid: Callable[[Params], Mapping[str, int]]  # M6.71, output -> first valid bar index
    compute: ComputeFn
    # cross-parameter rules a per-field schema cannot express (e.g. MACD fast < slow)
    validate: Callable[[Params], None] | None = None

    def minimum_lookback(self, params: Params) -> int:
        """Bars needed before the LAST output of this algorithm has a value."""

        return max(self.first_valid(params).values()) + 1

    def recommended_preroll(self, params: Params) -> int:
        """Bars to load before the visible range (M6.72-M6.73). Finite windows need exactly their
        lookback; recursive ones use the project convergence policy max(5*n, 250) (M6.25);
        cumulative ones need the anchor or a checkpoint, so no fixed number is right (0)."""

        if self.dependence is Dependence.CUMULATIVE:
            return 0
        exact = self.minimum_lookback(params) - 1
        if self.dependence is Dependence.FINITE_WINDOW:
            return exact
        return max(5 * max(exact, 1), 250)


@dataclass(frozen=True)
class IndicatorDocumentation:
    """Catalog-only metadata that accompanies one canonical registry definition."""

    formula_summary: str
    required_inputs: tuple[str, ...]
    source_section: str
    source_anchor: str


def _int(name: str, default: int, minimum: int = 1, maximum: int = 5000) -> ParamDef:
    return ParamDef(name, "int", default, float(minimum), float(maximum))


def normalize_parameters(
    definition: AlgorithmDefinition, given: Mapping[str, Any]
) -> dict[str, JsonScalar]:
    """Fill defaults, reject unknown names, wrong types and out-of-range values. Never coerces a
    bad value into a plausible one (a string "14" is not the integer 14)."""

    known = {p.name: p for p in definition.params}
    unknown = sorted(set(given) - set(known))
    if unknown:
        raise IndicatorParameterError(f"{definition.indicator_id}: unknown parameter(s) {unknown}")
    result: dict[str, JsonScalar] = {}
    for name, param in known.items():
        value = given.get(name, param.default)
        if param.kind == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise IndicatorParameterError(f"{name} must be an integer, got {value!r}")
        elif param.kind == "float":
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise IndicatorParameterError(f"{name} must be a number, got {value!r}")
            if value != value or value in (float("inf"), float("-inf")):
                raise IndicatorParameterError(f"{name} must be finite")
            value = float(value)
        elif value not in param.choices:
            raise IndicatorParameterError(
                f"{name} must be one of {list(param.choices)}, got {value!r}"
            )
        if param.kind != "enum":
            assert isinstance(value, int | float)  # noqa: S101
            if param.minimum is not None and value < param.minimum:
                raise IndicatorParameterError(f"{name} must be >= {param.minimum:g}, got {value!r}")
            if param.maximum is not None and value > param.maximum:
                raise IndicatorParameterError(f"{name} must be <= {param.maximum:g}, got {value!r}")
        result[name] = value
    if definition.validate is not None:
        definition.validate(result)
    return result


# -- input helpers --------------------------------------------------------------------------------
def _source(source: list[float] | None) -> list[float]:
    if source is None:
        raise IndicatorParameterError("this indicator needs a price source")
    return source


def _volume(columns: BarColumns) -> Sequence[float]:
    if columns.volume is None:
        raise UnsupportedSeriesError("this indicator requires volume and the series has none")
    return columns.volume


class UnsupportedSeriesError(ValueError):
    """The indicator cannot run on this series (e.g. VWAP without volume). Volume is never
    replaced by 1 (M6.56)."""


class ProfileNotSupportedError(ValueError):
    """The requested compatibility profile is not implemented for this algorithm."""


def _validate_vwap(p: Params) -> None:
    if p["anchor"] == "CUSTOM_TIMESTAMP" and int(p["anchor_time_s"]) <= 0:
        raise IndicatorParameterError("anchor_time_s is required for a CUSTOM_TIMESTAMP anchor")
    if p["anchor"] != "CUSTOM_TIMESTAMP" and int(p["anchor_time_s"]) != 0:
        raise IndicatorParameterError("anchor_time_s applies only to a CUSTOM_TIMESTAMP anchor")


def _single(name: str, series: Series | StatefulSeries) -> dict[str, Series | StatefulSeries]:
    return {name: series}


# -- definitions ----------------------------------------------------------------------------------
_P1 = frozenset({CompatibilityProfile.PLATFORM_V1})
_P1_TALIB = frozenset({CompatibilityProfile.PLATFORM_V1, CompatibilityProfile.TALIB_0_7_1})
_C = IndicatorSource.CLOSE


def _ma_definition(
    indicator_id: str,
    label: str,
    aliases: tuple[str, ...],
    kernel: Callable[[Sequence[float | None], int], Series],
    dependence: Dependence,
) -> AlgorithmDefinition:
    return AlgorithmDefinition(
        indicator_id,
        label,
        aliases,
        IndicatorCategory.OVERLAY,
        dependence,
        "1",
        (_int("length", 9),),
        ("value",),
        _C,
        False,
        False,
        _P1,
        lambda p: {"value": int(p["length"]) - 1},
        lambda p, c, s, profile: _single("value", kernel(_source(s), int(p["length"]))),
    )


def _macd_rules(p: Params) -> None:
    if int(p["fast"]) >= int(p["slow"]):
        raise IndicatorParameterError(
            f"fast ({p['fast']}) must be smaller than slow ({p['slow']}); it is never swapped"
        )


def _bollinger(
    p: Params, c: BarColumns, s: list[float] | None, _: CompatibilityProfile
) -> dict[str, Series | StatefulSeries]:
    result = kernels.bollinger(
        _source(s), int(p["length"]), float(p["multiplier"]), str(p["basis"])
    )
    return {"upper": result.upper, "basis": result.basis, "lower": result.lower}


def _macd(
    p: Params, c: BarColumns, s: list[float] | None, _: CompatibilityProfile
) -> dict[str, Series | StatefulSeries]:
    result = kernels.macd(_source(s), int(p["fast"]), int(p["slow"]), int(p["signal"]))
    return {"macd": result.macd, "signal": result.signal, "histogram": result.histogram}


def _stochastic(
    p: Params, c: BarColumns, s: list[float] | None, _: CompatibilityProfile
) -> dict[str, Series | StatefulSeries]:
    result = kernels.stochastic(
        c.high, c.low, c.close, int(p["period_k"]), int(p["smooth_k"]), int(p["period_d"])
    )
    return {"fast_k": result.fast_k, "k": result.k, "d": result.d}


def _dmi(
    p: Params, c: BarColumns, s: list[float] | None, _: CompatibilityProfile
) -> dict[str, Series | StatefulSeries]:
    result = kernels.dmi_adx(c.high, c.low, c.close, int(p["di_length"]), int(p["adx_smoothing"]))
    return {"plus_di": result.plus_di, "minus_di": result.minus_di, "adx": result.adx}


def _vwap(
    p: Params, c: BarColumns, s: list[float] | None, _: CompatibilityProfile
) -> dict[str, Series | StatefulSeries]:
    if c.anchors is None:
        raise UnsupportedSeriesError("VWAP needs an anchor id per bar from M4 session data")
    return _single("value", kernels.vwap(c.high, c.low, c.close, _volume(c), c.anchors))


def _obv(
    p: Params, c: BarColumns, s: list[float] | None, profile: CompatibilityProfile
) -> dict[str, Series | StatefulSeries]:
    return _single("value", kernels.obv(c.close, _volume(c), profile))


ALGORITHMS: Mapping[str, AlgorithmDefinition] = {
    d.indicator_id: d
    for d in (
        _ma_definition("sma", "Simple Moving Average", (), kernels.sma, Dependence.FINITE_WINDOW),
        _ma_definition("ema", "Exponential Moving Average", (), kernels.ema, Dependence.RECURSIVE),
        _ma_definition("wma", "Weighted Moving Average", (), kernels.wma, Dependence.FINITE_WINDOW),
        _ma_definition(
            "rma",
            "Smoothed Moving Average (RMA)",
            ("SMMA", "Wilder MA", "Wilder smoothing"),
            kernels.rma,
            Dependence.RECURSIVE,
        ),
        AlgorithmDefinition(
            "rsi",
            "Relative Strength Index",
            (),
            IndicatorCategory.OSCILLATOR,
            Dependence.RECURSIVE,
            "1",
            (_int("length", 14),),
            ("value",),
            _C,
            False,
            False,
            _P1,
            lambda p: {"value": int(p["length"])},
            lambda p, c, s, profile: _single("value", kernels.rsi(_source(s), int(p["length"]))),
        ),
        AlgorithmDefinition(
            "macd",
            "MACD",
            (),
            IndicatorCategory.MOMENTUM_MULTI_SERIES,
            Dependence.RECURSIVE,
            "1",
            (_int("fast", 12), _int("slow", 26, 2), _int("signal", 9)),
            ("macd", "signal", "histogram"),
            _C,
            False,
            False,
            _P1,
            lambda p: {
                "macd": int(p["slow"]) - 1,
                "signal": int(p["slow"]) + int(p["signal"]) - 2,
                "histogram": int(p["slow"]) + int(p["signal"]) - 2,
            },
            _macd,
            _macd_rules,
        ),
        AlgorithmDefinition(
            "bb",
            "Bollinger Bands",
            ("Bollinger",),
            IndicatorCategory.OVERLAY,
            Dependence.FINITE_WINDOW,
            "1",
            (
                _int("length", 20),
                ParamDef("multiplier", "float", 2.0, 0.0, 100.0),
                ParamDef("basis", "enum", "SMA", choices=("SMA", "EMA", "WMA", "RMA")),
            ),
            ("upper", "basis", "lower"),
            _C,
            False,
            False,
            _P1,
            lambda p: {k: int(p["length"]) - 1 for k in ("upper", "basis", "lower")},
            _bollinger,
        ),
        AlgorithmDefinition(
            "atr",
            "Average True Range",
            (),
            IndicatorCategory.VOLATILITY,
            Dependence.RECURSIVE,
            "1",
            (_int("length", 14),),
            ("value",),
            None,
            False,
            False,
            _P1,
            lambda p: {"value": int(p["length"])},
            lambda p, c, s, profile: _single(
                "value", kernels.atr(c.high, c.low, c.close, int(p["length"]))
            ),
        ),
        AlgorithmDefinition(
            "natr",
            "Normalized ATR",
            (),
            IndicatorCategory.VOLATILITY,
            Dependence.RECURSIVE,
            "1",
            (_int("length", 14),),
            ("value",),
            None,
            False,
            False,
            _P1,
            lambda p: {"value": int(p["length"])},
            lambda p, c, s, profile: _single(
                "value", kernels.natr(c.high, c.low, c.close, int(p["length"]))
            ),
        ),
        AlgorithmDefinition(
            "stoch",
            "Stochastic",
            ("Stochastic Oscillator",),
            IndicatorCategory.OSCILLATOR,
            Dependence.FINITE_WINDOW,
            "1",
            (_int("period_k", 14), _int("smooth_k", 3), _int("period_d", 3)),
            ("fast_k", "k", "d"),
            None,
            False,
            False,
            _P1,
            lambda p: {
                "fast_k": int(p["period_k"]) - 1,
                "k": int(p["period_k"]) + int(p["smooth_k"]) - 2,
                "d": int(p["period_k"]) + int(p["smooth_k"]) + int(p["period_d"]) - 3,
            },
            _stochastic,
        ),
        AlgorithmDefinition(
            "vwap",
            "Volume Weighted Average Price",
            (),
            IndicatorCategory.OVERLAY,
            Dependence.CUMULATIVE,
            "1",
            (
                ParamDef(
                    "anchor",
                    "enum",
                    "SESSION",
                    choices=("SESSION", "WEEK", "MONTH", "QUARTER", "YEAR", "CUSTOM_TIMESTAMP"),
                ),
                # seconds since 1970 (UTC); used only by CUSTOM_TIMESTAMP, which is the one anchor
                # that needs an instant (M6.221). Seconds, not nanoseconds: a JSON number the
                # browser can hold exactly.
                ParamDef("anchor_time_s", "int", 0, 0.0, 4_102_444_800.0),
            ),
            ("value",),
            IndicatorSource.HLC3,
            True,
            True,
            _P1,
            lambda p: {"value": 0},  # the first anchor bar with positive cumulative volume
            _vwap,
            _validate_vwap,
        ),
        AlgorithmDefinition(
            "dmi",
            "Directional Movement (DMI/ADX)",
            ("ADX", "DMI"),
            IndicatorCategory.TREND_STRENGTH,
            Dependence.RECURSIVE,
            "1",
            (_int("di_length", 14), _int("adx_smoothing", 14)),
            ("plus_di", "minus_di", "adx"),
            None,
            False,
            False,
            _P1,
            lambda p: {
                "plus_di": int(p["di_length"]),
                "minus_di": int(p["di_length"]),
                "adx": int(p["di_length"]) + int(p["adx_smoothing"]) - 1,
            },
            _dmi,
        ),
        AlgorithmDefinition(
            "roc",
            "Rate of Change",
            ("Momentum",),
            IndicatorCategory.OSCILLATOR,
            Dependence.FINITE_WINDOW,
            "1",
            (_int("length", 9),),
            ("value",),
            _C,
            False,
            False,
            _P1,
            lambda p: {"value": int(p["length"])},
            lambda p, c, s, profile: _single("value", kernels.roc(_source(s), int(p["length"]))),
        ),
        AlgorithmDefinition(
            "obv",
            "On-Balance Volume",
            (),
            IndicatorCategory.VOLUME_CUMULATIVE,
            Dependence.CUMULATIVE,
            "1",
            (),
            ("value",),
            None,
            True,
            False,
            _P1_TALIB,
            lambda p: {"value": 0},
            _obv,
        ),
        AlgorithmDefinition(
            "vwma",
            "Volume Weighted Moving Average",
            (),
            IndicatorCategory.OVERLAY,
            Dependence.FINITE_WINDOW,
            "1",
            (_int("length", 20),),
            ("value",),
            _C,
            True,
            False,
            _P1,
            lambda p: {"value": int(p["length"]) - 1},
            lambda p, c, s, profile: _single(
                "value", kernels.vwma(_source(s), _volume(c), int(p["length"]))
            ),
        ),
    )
}


INDICATOR_DOCUMENTATION: Mapping[str, IndicatorDocumentation] = {
    "sma": IndicatorDocumentation(
        "Arithmetic mean of the last length source values.",
        ("selected price source",),
        "M6.20-M6.22 SMA",
        "m620-sma-----simple-moving-average",
    ),
    "ema": IndicatorDocumentation(
        "Exponential mean with alpha 2/(length+1), seeded by the first length-value SMA.",
        ("selected price source",),
        "M6.23-M6.25 EMA",
        "m623-ema-----exponential-moving-average",
    ),
    "wma": IndicatorDocumentation(
        "Linear weighted mean with weights 1 through length, newest value weighted highest.",
        ("selected price source",),
        "M6.26-M6.27 WMA",
        "m626-wma-----linearly-weighted-moving-average",
    ),
    "rma": IndicatorDocumentation(
        "Wilder moving average, mean-seeded then updated with alpha 1/length.",
        ("selected price source",),
        "M6.28-M6.29 RMA",
        "m628-rma--wilder-smoothing",
    ),
    "rsi": IndicatorDocumentation(
        "100 - 100/(1 + Wilder-average gain / Wilder-average loss).",
        ("selected price source",),
        "M6.30-M6.34 RSI",
        "m630-rsi-----relative-strength-index",
    ),
    "macd": IndicatorDocumentation(
        "Fast EMA minus slow EMA, with an EMA signal and line-minus-signal histogram.",
        ("selected price source",),
        "M6.35-M6.38 MACD",
        "m635-macd",
    ),
    "bb": IndicatorDocumentation(
        "Moving-average basis plus/minus multiplier times raw-window population deviation.",
        ("selected price source",),
        "M6.39-M6.43 Bollinger Bands",
        "m639-bollinger-bands",
    ),
    "atr": IndicatorDocumentation(
        "Wilder average of true range, including the previous-close overnight gap.",
        ("high", "low", "close"),
        "M6.44-M6.46 ATR",
        "m644-atr-----average-true-range",
    ),
    "natr": IndicatorDocumentation(
        "Average True Range divided by close and expressed as a percentage.",
        ("high", "low", "close"),
        "M6.70 NATR",
        "m670-optional-natr",
    ),
    "stoch": IndicatorDocumentation(
        "Close position inside the rolling high-low range, smoothed into K and D.",
        ("high", "low", "close"),
        "M6.47-M6.50 Stochastic",
        "m647-stochastic-oscillator",
    ),
    "vwap": IndicatorDocumentation(
        "Anchor-cumulative typical-price times volume divided by cumulative volume.",
        ("high", "low", "close", "volume", "M4 session/period anchor ids"),
        "M6.51-M6.56 VWAP",
        "m651-vwap",
    ),
    "dmi": IndicatorDocumentation(
        "Wilder-smoothed directional movement and true range, with DX smoothed into ADX.",
        ("high", "low", "close"),
        "M6.57-M6.62 DMI/ADX",
        "m657-adx--dmi",
    ),
    "roc": IndicatorDocumentation(
        "Percentage change from the source value length bars earlier.",
        ("selected price source",),
        "M6.63-M6.64 ROC",
        "m663-roc-----rate-of-change",
    ),
    "obv": IndicatorDocumentation(
        "Cumulative signed volume: add, subtract or hold according to close direction.",
        ("close", "volume"),
        "M6.65-M6.68 OBV",
        "m665-obv-----on-balance-volume",
    ),
    "vwma": IndicatorDocumentation(
        "Rolling source-times-volume sum divided by rolling volume sum.",
        ("selected price source", "volume"),
        "M6.69 VWMA",
        "m669-optional-vwma",
    ),
}


def _check_documentation_complete() -> None:
    missing = set(ALGORITHMS) - set(INDICATOR_DOCUMENTATION)
    extra = set(INDICATOR_DOCUMENTATION) - set(ALGORITHMS)
    if missing or extra:
        raise RuntimeError(f"indicator documentation mismatch: missing={missing} extra={extra}")


_check_documentation_complete()


def find_algorithm(name: str) -> AlgorithmDefinition | None:
    """By id or by a searchable alias (case-insensitive): SMMA and Wilder smoothing are RMA."""

    lowered = name.strip().lower()
    for definition in ALGORITHMS.values():
        if lowered == definition.indicator_id or lowered in (a.lower() for a in definition.aliases):
            return definition
    return None


def registry_build_id() -> str:
    """A checksum of everything that defines the registry's public contract (M6.326): algorithm ids,
    versions, parameter schemas, outputs and profiles. It changes when any of them changes, so a
    cached result or a client built against another registry can be told apart."""

    description = [
        {
            "id": d.indicator_id,
            "version": d.version,
            "params": [
                [p.name, p.kind, p.default, p.minimum, p.maximum, list(p.choices)] for p in d.params
            ],
            "outputs": list(d.outputs),
            "source": None if d.default_source is None else d.default_source.value,
            "volume": d.needs_volume,
            "anchors": d.needs_anchors,
            "profiles": sorted(p.value for p in d.profiles),
        }
        for d in ALGORITHMS.values()
    ]
    text = json.dumps(description, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:32]
