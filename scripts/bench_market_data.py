"""Local benchmark for the M4.144 targets (synthetic data, no network, no database).

    cd apps/api && uv run python ../../scripts/bench_market_data.py

Measures: p95 of reading 10k and 100k one-minute bars from Parquet through DuckDB, the normalizer's
synthetic throughput (small Alpaca trade messages / second) and the browser fan-out enqueue p95
with many subscribed clients. These are project acceptance targets on THIS machine, not service
guarantees; the numbers are printed and recorded in docs/evidence/M04-gate.md by a person.
"""

from __future__ import annotations

import statistics
import tempfile
import time
import uuid
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from trading_platform.marketdata.bus import Channel, MarketDataBus, Resolution
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar, MarketTrade
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.messages import AlpacaNormalizer

INSTRUMENT = uuid.UUID(int=1)
T0 = 1_700_000_040 * NS_PER_SECOND
MINUTE = 60 * NS_PER_SECOND


def p95(samples: list[float]) -> float:
    return statistics.quantiles(samples, n=20)[18] if len(samples) >= 20 else max(samples)


def make_bars(count: int) -> list[MarketBar]:
    base = MarketBar(
        instrument_id=INSTRUMENT,
        provider_id="alpaca",
        feed_id="iex",
        quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
        timeframe_seconds=60,
        bar_start_ns=T0,
        bar_end_ns=T0 + MINUTE,
        open=Decimal("100.10"),
        high=Decimal("100.50"),
        low=Decimal("99.90"),
        close=Decimal("100.20"),
        volume=Decimal("1234"),
        vwap=Decimal("100.15"),
        trade_count=17,
        adjustment_mode=AdjustmentMode.RAW,
        aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
        session_kind=SessionKind.REGULAR,
        revision=1,
        settlement_state=BarSettlementState.SETTLED_BY_POLICY,
        received_at_ns=T0,
        last_observed_at_ns=T0,
    )
    return [
        replace(base, bar_start_ns=T0 + i * MINUTE, bar_end_ns=T0 + (i + 1) * MINUTE)
        for i in range(count)
    ]


def bench_reads(root: Path, count: int, repeats: int = 20, *, columnar: bool = False) -> float:
    store = HistoricalBarStore(root)
    reader = store.read_bars_table if columnar else store.read_bars
    times: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        bars = reader(
            provider_id="alpaca",
            feed_id="iex",
            timeframe_seconds=60,
            instrument_id=INSTRUMENT,
            start_ns=T0,
            end_ns=T0 + count * MINUTE,
        )
        times.append((time.perf_counter() - started) * 1000)
        if bars is None or len(bars) != count:
            raise SystemExit("the benchmark read the wrong number of bars")
    return p95(times)


def bench_normalizer(events: int = 50_000) -> float:
    normalizer = AlpacaNormalizer(lambda s: INSTRUMENT, clock_ns=time.time_ns)
    message = {
        "T": "t",
        "S": "AAPL",
        "i": 1,
        "x": "D",
        "p": 126.55,
        "s": 100,
        "c": ["@"],
        "t": "2026-09-21T14:30:01.123456789Z",
    }
    started = time.perf_counter()
    for i in range(events):
        message["i"] = i
        normalizer.normalize(message, received_at_ns=0)
    return events / (time.perf_counter() - started)


class _Resolver:
    def resolve(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution:
        return Resolution("alpaca", "iex", MarketDataQuality.FREE_EXCHANGE_LIMITED)


def bench_fanout(clients: int = 200, events: int = 2_000) -> float:
    bus = MarketDataBus(_Resolver())
    for i in range(clients):
        bus.connect(f"c{i}", max_queue=1000)
        bus.subscribe(
            f"c{i}",
            {
                "type": "subscribe",
                "request_id": "r",
                "subscriptions": [{"instrument_id": str(INSTRUMENT), "channels": ["trade"]}],
            },
        )
    trade = MarketTrade(
        instrument_id=INSTRUMENT,
        provider_id="alpaca",
        feed_id="iex",
        quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
        provider_trade_id="t",
        provider_sequence=None,
        venue_code=None,
        price=Decimal("100.5"),
        size=Decimal("10"),
        conditions=(),
        event_time_ns=T0,
        received_at_ns=T0,
        normalized_at_ns=T0,
        status=TradeStatus.ACTIVE,
        correction_of_provider_trade_id=None,
    )
    times: list[float] = []
    for i in range(events):
        event = ProviderEvent(trade=replace(trade, provider_trade_id=str(i)))
        started = time.perf_counter()
        bus.publish([event])
        times.append((time.perf_counter() - started) * 1000)
        if i % 100 == 0:  # the browsers keep up: drain them
            for c in list(bus._clients.values()):
                c.drain()
    return p95(times)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        HistoricalBarStore(root).write_bars(make_bars(100_000))
        for label, columnar in (("columnar (Arrow)", True), ("as MarketBar objects", False)):
            small, large = (bench_reads(root, n, columnar=columnar) for n in (10_000, 100_000))
            print(
                f"{label:22} 10k p95 = {small:7.1f} ms (<=250) 100k p95 = {large:7.1f} ms (<=750)"
            )
    print(f"normalizer          = {bench_normalizer():8.0f} events/s (target >= 10000)")
    print(f"fan-out enqueue p95 = {bench_fanout():8.3f} ms   (target <= 20; 200 clients)")


if __name__ == "__main__":
    main()
