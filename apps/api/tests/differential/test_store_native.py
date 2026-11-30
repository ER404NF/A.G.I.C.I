"""Cross-read tests: the Rust Parquet store against the Python store, in both directions (ADR-0095).

The files are not byte-identical (writers embed their own metadata), so what is compared is what
matters: the layout (bucket, partition directory, manifest entry), that each side reads the other's
files with identical bars, that Python's own ``fsck`` accepts Rust's files and manifest entries, and
that revisions resolve across fragments. Skipped without the compiled extension.
"""

from __future__ import annotations

import json
import random
import uuid
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest

from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import MarketBar
from trading_platform.marketdata.parquet_store import (
    BAR_SCHEMA,
    FileManifestEntry,
    HistoricalBarStore,
    StoreError,
    instrument_bucket,
    partition_dir,
)

native = pytest.importorskip("agici_native")

T0 = 1_767_225_600  # 2026-01-01T00:00:00Z
MIN = 60
INSTRUMENTS = [uuid.UUID(int=n * 104729 + 12345) for n in range(1, 6)]


def make_bar(
    rng: random.Random,
    instrument: uuid.UUID,
    minute: int,
    *,
    revision: int = 1,
    observed: int = 1,
    provider: str = "coinbase_exchange",
    feed: str = "public_rest",
    tf: int = 60,
    adjustment: AdjustmentMode = AdjustmentMode.RAW,
) -> MarketBar:
    low = Decimal(rng.randint(1, 500)) + Decimal(rng.randint(0, 10**9)) / Decimal(10**9)
    high = low + Decimal(rng.randint(0, 20)) + Decimal(rng.randint(0, 10**6)) / Decimal(10**6)
    start = (T0 + minute * tf) * 10**9
    return MarketBar(
        instrument_id=instrument,
        provider_id=provider,
        feed_id=feed,
        quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE,
        timeframe_seconds=tf,
        bar_start_ns=start,
        bar_end_ns=start + tf * 10**9,
        open=low,
        high=high,
        low=low,
        close=high,
        volume=Decimal(rng.randint(0, 10**6)) / Decimal(10**4),
        vwap=None if rng.random() < 0.5 else (low + high) / 2 if False else low,
        trade_count=None if rng.random() < 0.5 else rng.randint(0, 999),
        adjustment_mode=adjustment,
        aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
        session_kind=SessionKind.CONTINUOUS_24_7,
        revision=revision,
        settlement_state=BarSettlementState.SETTLED_BY_POLICY,
        received_at_ns=start + 5,
        last_observed_at_ns=observed,
    )


def to_json(bar: MarketBar) -> dict[str, object]:
    return {
        "instrument_id": str(bar.instrument_id),
        "provider_id": bar.provider_id,
        "feed_id": bar.feed_id,
        "quality": bar.quality.value,
        "timeframe_seconds": bar.timeframe_seconds,
        "bar_start_ns": bar.bar_start_ns,
        "bar_end_ns": bar.bar_end_ns,
        "open": str(bar.open),
        "high": str(bar.high),
        "low": str(bar.low),
        "close": str(bar.close),
        "volume": str(bar.volume),
        "vwap": None if bar.vwap is None else str(bar.vwap),
        "trade_count": bar.trade_count,
        "adjustment_mode": bar.adjustment_mode.value,
        "aggregation_origin": bar.aggregation_origin.value,
        "session_kind": bar.session_kind.value,
        "revision": bar.revision,
        "settlement_state": bar.settlement_state.value,
        "received_at_ns": bar.received_at_ns,
        "last_observed_at_ns": bar.last_observed_at_ns,
    }


def rust_write(root: Path, bars: list[MarketBar]) -> list[dict[str, object]]:
    return json.loads(native.store_write(str(root), json.dumps([to_json(b) for b in bars])))


def rust_read(root: Path, bar: MarketBar, start_ns: int, end_ns: int) -> list[dict[str, object]]:
    return json.loads(
        native.store_read(
            str(root),
            bar.provider_id,
            bar.feed_id,
            bar.timeframe_seconds,
            str(bar.instrument_id),
            start_ns,
            end_ns,
            bar.adjustment_mode.value,
        )
    )


def same_bars(rust: list[dict[str, object]], python: list[MarketBar]) -> None:
    assert len(rust) == len(python)
    for mine, theirs in zip(rust, python, strict=True):
        expected = to_json(theirs)
        for key, value in expected.items():
            if key in {"open", "high", "low", "close", "volume", "vwap"}:
                assert (None if mine[key] is None else Decimal(str(mine[key]))) == (
                    None if value is None else Decimal(str(value))
                ), key
            else:
                assert mine[key] == value, key


def series(rng: random.Random, count: int = 40) -> list[MarketBar]:
    return [make_bar(rng, i, m) for i in INSTRUMENTS[:3] for m in range(count)]


def test_the_layout_agrees_with_python() -> None:
    rng = random.Random(1)
    for _ in range(500):
        bar = make_bar(
            rng,
            uuid.UUID(int=rng.getrandbits(128)),
            rng.randint(0, 50_000),
            tf=rng.choice([60, 300, 3600, 86400]),
            provider=rng.choice(["alpaca", "coinbase_exchange", "p-1"]),
            feed=rng.choice(["iex", "public_rest"]),
        )
        bucket, directory = native.store_layout(json.dumps(to_json(bar)))
        assert bucket == instrument_bucket(bar.instrument_id)
        assert directory == partition_dir(bar)


def test_python_writes_and_rust_reads(tmp_path: Path) -> None:
    rng = random.Random(2)
    bars = series(rng, 3000)  # several arrow batches per file
    HistoricalBarStore(tmp_path).write_bars(bars)
    python = HistoricalBarStore(tmp_path)
    for instrument in INSTRUMENTS[:3]:
        sample = next(b for b in bars if b.instrument_id == instrument)
        lo, hi = (T0 + 100 * MIN) * 10**9, (T0 + 2500 * MIN) * 10**9
        expected = python.read_bars(
            provider_id=sample.provider_id,
            feed_id=sample.feed_id,
            timeframe_seconds=60,
            instrument_id=instrument,
            start_ns=lo,
            end_ns=hi,
        )
        assert len(expected) > 2000
        same_bars(rust_read(tmp_path, sample, lo, hi), expected)


def test_rust_writes_and_python_reads_and_checks(tmp_path: Path) -> None:
    rng = random.Random(3)
    bars = series(rng, 3000)
    entries = rust_write(tmp_path, bars)
    store = HistoricalBarStore(tmp_path)

    # Python's own fsck accepts Rust's files against Rust's manifest entries
    manifest = [FileManifestEntry(**entry) for entry in entries]  # type: ignore[arg-type]
    assert store.fsck(manifest) == []
    for entry in manifest:
        schema = pq.read_schema(tmp_path / entry.file_path)
        assert schema.equals(BAR_SCHEMA, check_metadata=False)

    # the same bars written by Python give the same manifest shape (names differ: bytes differ)
    other = tmp_path.parent / (tmp_path.name + "-python")
    expected = HistoricalBarStore(other).write_bars(bars)
    key = lambda e: e.partition_path  # noqa: E731
    for mine, theirs in zip(sorted(manifest, key=key), sorted(expected, key=key), strict=True):
        assert (mine.partition_path, mine.row_count, mine.min_event_ns, mine.max_event_ns) == (
            theirs.partition_path,
            theirs.row_count,
            theirs.min_event_ns,
            theirs.max_event_ns,
        )
        assert mine.schema_version == theirs.schema_version and mine.data_kind == theirs.data_kind

    for instrument in INSTRUMENTS[:3]:
        sample = next(b for b in bars if b.instrument_id == instrument)
        lo, hi = (T0 + 10 * MIN) * 10**9, (T0 + 2900 * MIN) * 10**9
        python = store.read_bars(
            provider_id=sample.provider_id,
            feed_id=sample.feed_id,
            timeframe_seconds=60,
            instrument_id=instrument,
            start_ns=lo,
            end_ns=hi,
        )
        same_bars(rust_read(tmp_path, sample, lo, hi), python)
        assert [b.bar_start_ns for b in python] == sorted(b.bar_start_ns for b in python)
        assert {b.open for b in python} <= {b.open for b in bars}  # exact digits, not rounded


def test_a_write_is_idempotent(tmp_path: Path) -> None:
    rng = random.Random(4)
    bars = series(rng, 20)
    first = rust_write(tmp_path, bars)
    second = rust_write(tmp_path, bars)
    assert [e["file_path"] for e in first] == [e["file_path"] for e in second]
    files = sorted(p.name for p in tmp_path.rglob("*.parquet") if ".tmp" not in p.parts)
    assert len(files) == len(first), "the equivalent write left no duplicate"
    assert not list((tmp_path / ".tmp").glob("*")), "no temp file left behind"


def test_revisions_resolve_across_fragments_from_both_writers(tmp_path: Path) -> None:
    rng = random.Random(5)
    instrument = INSTRUMENTS[0]
    first = make_bar(rng, instrument, 5, revision=1, observed=10)
    second = make_bar(rng, instrument, 5, revision=2, observed=20)
    other = make_bar(rng, instrument, 6, revision=1, observed=10)
    rust_write(tmp_path, [first, other])
    HistoricalBarStore(tmp_path).write_bars([second])
    lo, hi = (T0 + 0) * 10**9, (T0 + 100 * MIN) * 10**9
    got = rust_read(tmp_path, first, lo, hi)
    assert [(b["bar_start_ns"], b["revision"]) for b in got] == [
        (first.bar_start_ns, 2),
        (other.bar_start_ns, 1),
    ]
    python = HistoricalBarStore(tmp_path).read_bars(
        provider_id=first.provider_id,
        feed_id=first.feed_id,
        timeframe_seconds=60,
        instrument_id=instrument,
        start_ns=lo,
        end_ns=hi,
    )
    same_bars(got, python)


def test_a_value_that_would_round_is_refused_by_both(tmp_path: Path) -> None:
    rng = random.Random(6)
    bar = make_bar(rng, INSTRUMENTS[0], 1)
    too_precise = Decimal("0.0000000000000000001")  # 19 fractional digits
    for field in ("open", "volume"):
        bad = dict(to_json(bar))
        bad[field] = str(too_precise)
        with pytest.raises(ValueError, match="holds exactly"):
            native.store_write(str(tmp_path), json.dumps([bad]))
    from dataclasses import replace

    with pytest.raises(StoreError):
        HistoricalBarStore(tmp_path / "py").write_bars([replace(bar, volume=too_precise)])
    assert not list(tmp_path.rglob("part-*.parquet")), "nothing was published"


def test_unusable_names_are_refused(tmp_path: Path) -> None:
    rng = random.Random(7)
    bar = make_bar(rng, INSTRUMENTS[0], 1, provider="a/b")
    with pytest.raises(ValueError, match="not usable in a path"):
        rust_write(tmp_path, [bar])
