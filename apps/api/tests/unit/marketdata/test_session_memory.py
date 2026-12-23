"""Prices that may be shown but not kept: every writer refuses them, and the memory is bounded."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.unit.marketdata.test_canonical_models import make_bar
from trading_platform.marketdata.ingest import ingest_bars
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.raw_artifacts import RawArtifactStore, RawKind
from trading_platform.marketdata.repository import (
    upsert_latest_bar,
    upsert_latest_quote,
    upsert_latest_trade,
)
from trading_platform.marketdata.session_memory import (
    NotStorableError,
    SessionMemory,
    assert_storable,
)

NOW = datetime(2026, 12, 23, tzinfo=UTC)


def bar(index: int = 0, instrument: uuid.UUID | None = None) -> Any:
    made = make_bar(index * 60 * 10**9)
    return replace(
        made, provider_id="tiingo", feed_id="fx", instrument_id=instrument or made.instrument_id
    )


async def test_every_way_to_write_market_data_refuses_tiingo(tmp_path: Path) -> None:
    session: Any = None  # reaching the database would fail in another way
    tick: Any = SimpleNamespace(provider_id="tiingo")
    for write in (upsert_latest_quote, upsert_latest_trade, upsert_latest_bar):
        with pytest.raises(NotStorableError):
            await write(session, tick)
    with pytest.raises(NotStorableError):
        await ingest_bars(session, HistoricalBarStore(tmp_path), [bar()], now=NOW)
    with pytest.raises(NotStorableError):
        HistoricalBarStore(tmp_path).write_bars([bar()])
    with pytest.raises(NotStorableError):
        RawArtifactStore(tmp_path).write(
            kind=RawKind.REST_BARS, provider_id="tiingo", feed_id="fx", day=NOW, body=b"1"
        )
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []
    assert_storable("alpaca")


def test_the_oldest_minutes_and_the_least_used_pair_go_first() -> None:
    memory = SessionMemory(max_instruments=2, max_bars=3)
    first, second, third = (uuid.UUID(int=n) for n in (1, 2, 3))
    for index in range(5):
        memory.put_bar(bar(index, first))
    minute = 60 * 10**9
    assert [b.bar_start_ns // minute for b in memory.bars(first, 0, 99 * minute)] == [2, 3, 4]
    assert memory.bars(first, 3 * minute, 4 * minute) == [memory.bars(first, 0, 99 * minute)[1]]
    memory.put_bar(bar(0, second))
    memory.put_bar(bar(5, first))
    memory.put_bar(bar(0, third))
    assert memory.last_bar(second) is None and memory.last_bar(first) is not None
    memory.clear()
    assert memory.last_bar(first) is None
