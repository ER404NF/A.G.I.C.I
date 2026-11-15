"""Local benchmark for the M6 indicator engine (M6.277-M6.280). Synthetic data, no network.

    cd apps/api && uv run python ../../scripts/bench_indicators.py

Measures, on THIS machine: the whole 15-indicator bundle over 10k and 50k bars (pure Python floats,
NumPy is not installed), one live append, and a mid-history revision for a recursive and a
finite-window indicator. The spec gives no numeric targets here; the numbers are recorded in
docs/evidence/M06-gate.md by a person, and checkpoints (which would improve the recursive cases)
are not built.
"""

from __future__ import annotations

import random
import time
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from trading_platform.indicators.engine import compute
from trading_platform.indicators.incremental import IncrementalIndicator
from trading_platform.indicators.registry import ALGORITHMS, BarColumns
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar

MINUTE = 60 * NS_PER_SECOND
T0 = 1_700_000_040 * NS_PER_SECOND


def columns(count: int) -> BarColumns:
    rng = random.Random(1)  # noqa: S311 - synthetic benchmark data
    close, price = [], 100.0
    for _ in range(count):
        price = max(1.0, price + rng.uniform(-1, 1))
        close.append(price)
    return BarColumns(
        open=close,
        high=[c + 0.5 for c in close],
        low=[c - 0.5 for c in close],
        close=close,
        volume=[1000.0] * count,
        anchors=[i // 390 for i in range(count)],
    )


def bars(count: int) -> list[MarketBar]:
    data = columns(count)
    return [
        MarketBar(
            instrument_id=UUID(int=1),
            provider_id="alpaca",
            feed_id="iex",
            quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
            timeframe_seconds=60,
            bar_start_ns=T0 + i * MINUTE,
            bar_end_ns=T0 + (i + 1) * MINUTE,
            open=Decimal(str(round(data.open[i], 4))),
            high=Decimal(str(round(data.high[i] + 0.001, 4))),
            low=Decimal(str(round(data.low[i] - 0.001, 4))),
            close=Decimal(str(round(data.close[i], 4))),
            volume=Decimal("1000"),
            vwap=None,
            trade_count=None,
            adjustment_mode=AdjustmentMode.RAW,
            aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
            session_kind=SessionKind.REGULAR,
            revision=1,
            settlement_state=BarSettlementState.SETTLED_BY_POLICY,
            received_at_ns=T0,
            last_observed_at_ns=T0,
        )
        for i in range(count)
    ]


def spec(indicator_id: str) -> IndicatorSpec:
    return IndicatorSpec(indicator_id, "1", {}, None, 60, "ALL_PROVIDER", "RAW")


def bundle_seconds(count: int) -> float:
    data = columns(count)
    started = time.perf_counter()
    for indicator_id in ALGORITHMS:
        compute(spec(indicator_id), data)
    return time.perf_counter() - started


def anchors(items: list[MarketBar]) -> list[int]:
    return [(b.bar_start_ns - T0) // (390 * MINUTE) for b in items]


def live_append_ms(indicator_id: str, count: int = 5000) -> float:
    items = bars(count + 1)
    live = IncrementalIndicator(spec(indicator_id), anchors=anchors)
    live.seed(items[:count])
    started = time.perf_counter()
    live.append(items[count])
    return (time.perf_counter() - started) * 1000


def revision_ms(indicator_id: str, count: int = 5000) -> float:
    items = bars(count)
    live = IncrementalIndicator(spec(indicator_id), anchors=anchors)
    live.seed(items)
    middle = count // 2
    revised = replace(items[middle], revision=2)
    started = time.perf_counter()
    live.revise(revised)
    return (time.perf_counter() - started) * 1000


def main() -> None:
    for count in (10_000, 50_000):
        print(f"all 15 indicators over {count:>6} bars: {bundle_seconds(count):6.2f} s")
    for indicator_id in ("sma", "rsi", "macd", "dmi"):
        print(f"live append on 5k bars, {indicator_id:<5}: {live_append_ms(indicator_id):8.2f} ms")
    for indicator_id in ("sma", "rsi", "dmi", "vwap"):
        print(
            f"mid-history revision, 5k bars, {indicator_id:<5}: {revision_ms(indicator_id):8.2f} ms"
        )


if __name__ == "__main__":
    main()
