"""Indicator specification, chart instance and the specification hash (M6.17-M6.18, M6.2).

A specification is the MATHEMATICS ("RSI(14, close) on 15-minute regular-session raw bars, profile
PLATFORM_V1"). Two specifications with the same hash produce the same numbers from the same bars.
A chart instance is one placement of a specification on a chart with its colours and reference
lines; style never enters the hash unless it changes the calculation, so recolouring a line does not
invalidate cached results or checkpoints.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from trading_platform.indicators.kernels import IndicatorSource
from trading_platform.indicators.versions import (
    ENGINE_VERSION,  # noqa: F401 - compatibility re-export for existing callers
    NUMERIC_TYPE,  # noqa: F401 - compatibility re-export for existing callers
    CompatibilityProfile,
)

JsonScalar = str | int | float | bool | None


@dataclass(frozen=True)
class IndicatorSpec:
    indicator_id: str  # the registry id, e.g. "rsi"
    algorithm_version: str
    parameters: Mapping[str, JsonScalar]
    source: IndicatorSource | None
    timeframe_seconds: int
    session_policy: str
    adjustment_mode: str
    compatibility_profile: CompatibilityProfile = CompatibilityProfile.PLATFORM_V1

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "indicator_id": self.indicator_id,
            "algorithm_version": self.algorithm_version,
            "parameters": {key: self.parameters[key] for key in sorted(self.parameters)},
            "source": None if self.source is None else self.source.value,
            "timeframe_seconds": self.timeframe_seconds,
            "session_policy": self.session_policy,
            "adjustment_mode": self.adjustment_mode,
            "compatibility_profile": self.compatibility_profile.value,
        }

    def canonical_json(self) -> str:
        # sorted keys, no whitespace, no non-ASCII escapes ambiguity: byte-stable across runs
        return json.dumps(
            self.canonical_payload(), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )

    @property
    def spec_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("ascii")).hexdigest()


@dataclass(frozen=True)
class IndicatorChartInstance:
    """One placement on a chart: the spec plus purely visual choices (M6.18)."""

    instance_id: str
    spec: IndicatorSpec
    style: Mapping[str, JsonScalar] = field(default_factory=dict)  # colours, line width, levels
    visible: bool = True
    pane: str | None = None  # "price" overlay or a pane id

    @property
    def spec_hash(self) -> str:
        return self.spec.spec_hash  # style is never part of it
