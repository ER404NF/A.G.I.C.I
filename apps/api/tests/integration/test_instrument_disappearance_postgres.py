"""Source-disappearance policy against a real PostgreSQL (M3.7.4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from tests.integration.conftest import Factory
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import Instrument, InstrumentStatusEvent
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import NASDAQ_LISTED_SOURCE_ID

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
_COLUMNS = ["Symbol", "Security Name", "Market Category", "Test Issue"]
_COLUMNS += ["Financial Status", "Round Lot Size", "ETF", "NextShares"]
HEADER = "|".join(_COLUMNS) + "\n"


def _file(symbols: list[str], filler: int) -> bytes:
    base = [(f"A{i:03d}", f"Company A{i} - Common Stock") for i in range(30)]
    base += [(s, f"{s} Corp - Common Stock") for s in symbols]
    base += [(f"F{filler:03d}", f"Filler {filler} - Common Stock")]  # keeps the bytes distinct
    rows = "".join(f"{s}|{n}|Q|N|N|100|N|N\n" for s, n in base)
    return (HEADER + rows + "File Creation Time: 0910202623:00|||||||\n").encode()


async def _run(factory: Factory, tmp_path: Path, symbols: list[str], day: int) -> None:
    at = T0 + timedelta(days=day)
    snapshot = RawSnapshot(NASDAQ_LISTED_SOURCE_ID, "file:///n", _file(symbols, day), at, "n.txt")
    result = await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), NASDAQ_LISTED_SOURCE_ID, snapshot, now=at
    )
    assert result.applied, result


async def _state(factory: Factory, symbol: str) -> tuple[str, list[str]]:
    async with factory() as session:
        instrument = (
            await session.execute(select(Instrument).where(Instrument.display_symbol == symbol))
        ).scalar_one()
        events = (
            (
                await session.execute(
                    select(InstrumentStatusEvent)
                    .where(InstrumentStatusEvent.instrument_id == instrument.instrument_id)
                    .order_by(InstrumentStatusEvent.observed_at, InstrumentStatusEvent.event_id)
                )
            )
            .scalars()
            .all()
        )
        # events of one run share a timestamp; a pending observation precedes its DEACTIVATED
        events = sorted(
            events,
            key=lambda e: (
                e.observed_at,
                0 if e.details.get("kind") == "SOURCE_MISSING_PENDING" else 1,
            ),
        )
        labels = [str(e.details.get("kind") or e.event_type) for e in events]
        return instrument.lifecycle_status, labels


async def test_two_consecutive_missing_snapshots_deactivate_but_never_delist(
    factory: Factory, tmp_path: Path
) -> None:
    await _run(factory, tmp_path, ["GONE"], 0)
    assert (await _state(factory, "GONE"))[0] == "ACTIVE"

    await _run(factory, tmp_path, [], 1)  # first missing snapshot
    status, labels = await _state(factory, "GONE")
    assert status == "ACTIVE"  # only observed, not acted on
    assert labels[-1] == "SOURCE_MISSING_PENDING"

    await _run(factory, tmp_path, [], 2)  # second consecutive missing snapshot
    status, labels = await _state(factory, "GONE")
    assert status == "INACTIVE"  # reversible; DELISTED needs stronger evidence
    assert labels[-2:] == ["SOURCE_MISSING_PENDING", "DEACTIVATED"]


async def test_reappearing_after_one_miss_resets_the_streak(
    factory: Factory, tmp_path: Path
) -> None:
    await _run(factory, tmp_path, ["BLIP"], 0)
    await _run(factory, tmp_path, [], 1)  # missing once
    await _run(factory, tmp_path, ["BLIP"], 2)  # back
    status, labels = await _state(factory, "BLIP")
    assert status == "ACTIVE" and "SOURCE_REAPPEARED" in labels
    await _run(factory, tmp_path, [], 3)  # missing again: streak restarts at 1, still active
    status, labels = await _state(factory, "BLIP")
    assert status == "ACTIVE" and labels[-1] == "SOURCE_MISSING_PENDING"


async def test_a_deactivated_instrument_is_reactivated_when_it_returns(
    factory: Factory, tmp_path: Path
) -> None:
    await _run(factory, tmp_path, ["COMEBACK"], 0)
    await _run(factory, tmp_path, [], 1)
    await _run(factory, tmp_path, [], 2)
    assert (await _state(factory, "COMEBACK"))[0] == "INACTIVE"
    await _run(factory, tmp_path, ["COMEBACK"], 3)
    status, labels = await _state(factory, "COMEBACK")
    assert status == "ACTIVE" and labels[-1] == "ACTIVATED"
