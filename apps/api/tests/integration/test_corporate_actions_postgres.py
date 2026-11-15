"""Corporate actions and split-adjusted series against real PostgreSQL and real Parquet (CLOSEOUT
04-06; M4.8, M4.40, M4.41; ADR-0085). The provider is a scripted local object; the bodies are
SYNTHETIC, written from Alpaca's documented field lists. No network, no keys."""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import make_bar
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata import cli
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.adjusted_series import build_split_adjusted_series
from trading_platform.marketdata.corporate_action_fetch import (
    MAX_PAGES,
    refresh_corporate_actions,
)
from trading_platform.marketdata.corporate_actions import (
    CorporateActionType,
    parse_alpaca_corporate_actions,
)
from trading_platform.marketdata.db_models import CorporateActionRow
from trading_platform.marketdata.enums import AdjustmentMode
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

AAPL = uuid.UUID(int=1)
NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
DAY = 86400
START, END = date(2020, 8, 1), date(2020, 9, 30)
KEY_ID, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"

FORWARD = {
    "id": "fs-1",
    "symbol": "AAPL",
    "cusip": "037833100",
    "new_rate": 4,
    "old_rate": 1,
    "process_date": "2020-08-31",
    "ex_date": "2020-08-31",
}
DIVIDEND = {
    "id": "cd-1",
    "symbol": "AAPL",
    "cusip": "037833100",
    "rate": 0.82,
    "special": False,
    "foreign": False,
    "process_date": "2020-08-07",
    "ex_date": "2020-08-07",
}


def page(token: str | None = None, **groups: list[dict[str, Any]]) -> bytes:
    return json.dumps({"corporate_actions": groups, "next_page_token": token}).encode()


class FakeSource:
    def __init__(self, *pages: bytes | Exception) -> None:
        self.pages = list(pages)
        self.calls: list[dict[str, Any]] = []
        self.closed = 0

    async def fetch_page(
        self, symbols: Any, start: date, end: date, *, types: Any = (), page_token: Any = None
    ) -> bytes:
        self.calls.append(
            {
                "symbols": list(symbols),
                "start": start,
                "end": end,
                "token": page_token,
                "types": list(types),
            }
        )
        item = self.pages.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def aclose(self) -> None:
        self.closed += 1


async def seed(factory: Factory, *symbols: str) -> dict[str, uuid.UUID]:
    """An equity per symbol on a U.S. venue; AAPL has the id the bar helpers use."""

    ids: dict[str, uuid.UUID] = {}
    async with factory() as session:
        venue = Venue(
            mic="XNAS",
            name="NASDAQ",
            country_code="US",
            lifecycle_status="ACTIVE",
            source_id="t",
            source_observed_at=NOW,
        )
        session.add(venue)
        await session.flush()
        for index, symbol in enumerate(symbols or ("AAPL",)):
            instrument_id = AAPL if symbol == "AAPL" else uuid.UUID(int=100 + index)
            ids[symbol] = instrument_id
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol=symbol,
                    display_name=symbol,
                    primary_venue_id=venue.venue_id,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()
    return ids


async def store(
    factory: Factory, body: bytes, *, at: datetime = NOW, ids: dict[str, uuid.UUID] | None = None
) -> repo.CorporateActionStoreResult:
    parsed = parse_alpaca_corporate_actions(body)
    async with factory() as session:
        result = await repo.store_corporate_actions(
            session,
            parsed.actions,
            observed_at=at,
            instrument_ids={"AAPL": AAPL} if ids is None else ids,
        )
        await session.commit()
    return result


async def row(factory: Factory, action_id: str) -> CorporateActionRow:
    async with factory() as session:
        found = await session.get(CorporateActionRow, ("alpaca", action_id))
    assert found is not None
    return found


class TestStoringWhatTheProviderSays:
    async def test_a_new_action_is_stored_with_every_time_and_rate(self, factory: Factory) -> None:
        await seed(factory)
        result = await store(factory, page(forward_splits=[FORWARD]))
        assert (result.inserted, result.revised, result.unchanged) == (1, 0, 0)
        stored = await row(factory, "fs-1")
        assert stored.instrument_id == AAPL and stored.action_type == "FORWARD_SPLIT"
        assert (stored.symbol, stored.cusip) == ("AAPL", "037833100")
        assert stored.ex_date == stored.effective_date == date(2020, 8, 31)
        assert stored.process_date == date(2020, 8, 31)
        assert (stored.old_rate, stored.new_rate, stored.rate) == (Decimal(1), Decimal(4), None)
        assert stored.provider_created_at is None  # the provider states none: nothing invented
        assert stored.first_seen_at == stored.last_seen_at == stored.ingested_at == NOW
        assert stored.revision == 1 and stored.details["new_rate"] == "4"

    async def test_seeing_it_again_unchanged_only_moves_last_seen(self, factory: Factory) -> None:
        await seed(factory)
        await store(factory, page(forward_splits=[FORWARD]))
        later = NOW + timedelta(days=1)
        result = await store(factory, page(forward_splits=[FORWARD]), at=later)
        assert (result.inserted, result.revised, result.unchanged) == (0, 0, 1)
        stored = await row(factory, "fs-1")
        assert (stored.first_seen_at, stored.ingested_at, stored.revision) == (NOW, NOW, 1)
        assert stored.last_seen_at == later

    async def test_a_changed_action_is_a_new_revision_and_first_seen_never_moves(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await store(factory, page(forward_splits=[FORWARD]))
        later = NOW + timedelta(days=2)
        corrected = {**FORWARD, "new_rate": 5}
        result = await store(factory, page(forward_splits=[corrected]), at=later)
        assert (result.inserted, result.revised, result.unchanged) == (0, 1, 0)
        stored = await row(factory, "fs-1")
        assert stored.revision == 2 and stored.new_rate == Decimal(5)
        assert stored.first_seen_at == NOW  # when we FIRST saw it
        assert stored.ingested_at == later == stored.last_seen_at  # when this version was stored

    async def test_a_row_without_an_instrument_gets_one_once_the_symbol_is_known(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await store(factory, page(forward_splits=[FORWARD]), ids={})
        assert (await row(factory, "fs-1")).instrument_id is None
        await store(factory, page(forward_splits=[FORWARD]), at=NOW + timedelta(hours=1))
        stored = await row(factory, "fs-1")
        assert stored.instrument_id == AAPL and stored.revision == 1  # mapped, not "changed"

    async def test_a_mapped_row_is_not_remapped_by_a_later_unmapped_sighting(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await store(factory, page(forward_splits=[FORWARD]))
        await store(factory, page(forward_splits=[FORWARD]), at=NOW + timedelta(hours=1), ids={})
        assert (await row(factory, "fs-1")).instrument_id == AAPL

    async def test_two_providers_may_use_the_same_action_id(self, factory: Factory) -> None:
        await seed(factory)
        await store(factory, page(forward_splits=[FORWARD]))
        parsed = parse_alpaca_corporate_actions(page(forward_splits=[FORWARD]), provider_id="other")
        async with factory() as session:
            result = await repo.store_corporate_actions(
                session, parsed.actions, observed_at=NOW, instrument_ids={"AAPL": AAPL}
            )
            await session.commit()
            count = (
                await session.execute(select(func.count()).select_from(CorporateActionRow))
            ).scalar_one()
        assert result.inserted == 1 and count == 2


class TestReadingThemBack:
    async def test_by_instrument_in_effective_date_order(self, factory: Factory) -> None:
        await seed(factory)
        late = {**DIVIDEND, "id": "late", "ex_date": "2021-01-01", "process_date": "2021-01-01"}
        await store(factory, page(cash_dividends=[late, DIVIDEND], forward_splits=[FORWARD]))
        async with factory() as session:
            rows = await repo.corporate_actions_for(session, AAPL)
        assert [r.provider_action_id for r in rows] == ["cd-1", "fs-1", "late"]

    async def test_by_type(self, factory: Factory) -> None:
        await seed(factory)
        await store(factory, page(cash_dividends=[DIVIDEND], forward_splits=[FORWARD]))
        async with factory() as session:
            rows = await repo.corporate_actions_for(
                session, AAPL, action_types=[CorporateActionType.FORWARD_SPLIT]
            )
        assert [r.provider_action_id for r in rows] == ["fs-1"]

    async def test_known_at_hides_what_this_system_had_not_yet_seen(self, factory: Factory) -> None:
        await seed(factory)
        await store(factory, page(cash_dividends=[DIVIDEND]), at=NOW)
        await store(factory, page(forward_splits=[FORWARD]), at=NOW + timedelta(days=10))
        async with factory() as session:
            before = await repo.corporate_actions_for(
                session, AAPL, known_at=NOW + timedelta(days=1)
            )
            exactly = await repo.corporate_actions_for(
                session, AAPL, known_at=NOW + timedelta(days=10)
            )
            nothing = await repo.corporate_actions_for(
                session, AAPL, known_at=NOW - timedelta(days=1)
            )
            everything = await repo.corporate_actions_for(session, AAPL)
        assert [r.provider_action_id for r in before] == ["cd-1"]
        assert [r.provider_action_id for r in exactly] == ["cd-1", "fs-1"]  # seen AT that moment
        assert nothing == [] and len(everything) == 2

    async def test_another_instruments_actions_are_not_returned(self, factory: Factory) -> None:
        ids = await seed(factory, "AAPL", "MSFT")
        other = {**FORWARD, "id": "ms-1", "symbol": "MSFT"}
        await store(factory, page(forward_splits=[FORWARD, other]), ids=ids)
        async with factory() as session:
            rows = await repo.corporate_actions_for(session, ids["MSFT"])
        assert [r.provider_action_id for r in rows] == ["ms-1"]


class TestRefreshing:
    async def refresh(self, factory: Factory, source: FakeSource, **kwargs: Any):  # type: ignore[no-untyped-def]
        async with factory() as session:
            report = await refresh_corporate_actions(
                session,
                source,
                kwargs.pop("symbols", ["aapl"]),
                START,
                END,
                observed_at=NOW,
                **kwargs,
            )
            if report.error is None:
                await session.commit()
            else:
                await session.rollback()
        return report

    async def test_pages_are_followed_until_the_token_runs_out(self, factory: Factory) -> None:
        await seed(factory)
        second = {**DIVIDEND, "id": "cd-2"}
        source = FakeSource(
            page("t1", forward_splits=[FORWARD]), page(None, cash_dividends=[second])
        )
        report = await self.refresh(factory, source)
        assert report.error is None and report.pages == 2 and report.actions_returned == 2
        assert (report.inserted, report.revised, report.unchanged, report.unmapped) == (2, 0, 0, 0)
        assert [c["token"] for c in source.calls] == [None, "t1"]
        assert source.calls[0]["symbols"] == ["AAPL"] and source.calls[0]["start"] == START

    async def test_a_second_run_changes_nothing(self, factory: Factory) -> None:
        await seed(factory)
        await self.refresh(factory, FakeSource(page(forward_splits=[FORWARD])))
        report = await self.refresh(factory, FakeSource(page(forward_splits=[FORWARD])))
        assert (report.inserted, report.revised, report.unchanged) == (0, 0, 1)

    async def test_a_symbol_the_master_lacks_is_kept_unmapped_and_said(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        ghost = {**FORWARD, "id": "gh-1", "symbol": "GHOST"}
        report = await self.refresh(
            factory, FakeSource(page(forward_splits=[FORWARD, ghost])), symbols=["AAPL", "GHOST"]
        )
        assert report.inserted == 2 and report.unmapped == 1
        assert any("no instrument in the master" in w for w in report.warnings)
        assert (await row(factory, "gh-1")).instrument_id is None
        assert (await row(factory, "fs-1")).instrument_id == AAPL

    async def test_a_symbol_naming_two_instruments_is_not_guessed(self, factory: Factory) -> None:
        await seed(factory)
        async with factory() as session:  # a second AAPL, say a different listing
            session.add(
                Instrument(
                    instrument_id=uuid.UUID(int=555),
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol="AAPL",
                    display_name="Another AAPL",
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
            await session.commit()
        report = await self.refresh(factory, FakeSource(page(forward_splits=[FORWARD])))
        assert report.ambiguous_symbols == ["AAPL"] and report.unmapped == 1
        assert any("NOT guessed" in w for w in report.warnings)
        assert (await row(factory, "fs-1")).instrument_id is None

    async def test_an_action_about_a_symbol_nobody_asked_for_is_said(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        other = {**FORWARD, "id": "x-1", "symbol": "OTHER"}
        report = await self.refresh(factory, FakeSource(page(forward_splits=[FORWARD, other])))
        assert any("not asked for" in w for w in report.warnings)

    async def test_unreadable_items_and_unknown_types_are_counted_and_the_rest_stored(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        body = page(forward_splits=[FORWARD, {"id": "bad"}], tender_offers=[{"id": "t"}])
        report = await self.refresh(factory, FakeSource(body))
        assert report.inserted == 1 and report.unparsable == 1
        assert report.unknown_types == {"tender_offers": 1}
        assert any("could not be read" in w for w in report.warnings)
        assert any("tender_offers" in w for w in report.warnings)

    async def test_a_provider_error_is_reported_and_stores_nothing(self, factory: Factory) -> None:
        await seed(factory)
        down = ProviderError("alpaca_corporate_actions", ProviderErrorCategory.AUTH, "refused")
        source = FakeSource(page("t1", forward_splits=[FORWARD]), down)
        report = await self.refresh(factory, source)
        assert report.error is not None and "AUTH" in report.error and report.pages == 1
        async with factory() as session:  # the caller rolled back: nothing half stored
            count = (
                await session.execute(select(func.count()).select_from(CorporateActionRow))
            ).scalar_one()
        assert count == 0

    async def test_an_answer_that_is_not_the_envelope_is_reported(self, factory: Factory) -> None:
        await seed(factory)
        report = await self.refresh(factory, FakeSource(b'{"nothing": true}'))
        assert report.error is not None and "could not be read" in report.error

    async def test_a_provider_that_never_stops_paging_is_stopped(self, factory: Factory) -> None:
        await seed(factory)
        source = FakeSource(*[page("again") for _ in range(MAX_PAGES + 1)])
        report = await self.refresh(factory, source)
        assert (
            report.error == "the provider kept paging: stopped" and len(source.calls) == MAX_PAGES
        )

    async def test_the_type_filter_reaches_every_page(self, factory: Factory) -> None:
        await seed(factory)
        source = FakeSource(page("t1"), page())
        await self.refresh(factory, source, types=["forward_split"])
        assert [c["types"] for c in source.calls] == [["forward_split"], ["forward_split"]]
        assert [c["token"] for c in source.calls] == [None, "t1"]

    async def test_blank_symbols_are_dropped_and_duplicates_asked_once(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        source = FakeSource(page())
        await self.refresh(factory, source, symbols=["aapl", " AAPL ", "", "msft"])
        assert source.calls[0]["symbols"] == ["AAPL", "MSFT"]


# -- the adjusted series, end to end on real Parquet ---------------------------------------------
def daily(day: date, close: str, volume: str = "1000") -> Any:
    """A daily RAW bar for ``day`` stamped at New York midnight (04:00 UTC in summer)."""

    start = int(datetime(day.year, day.month, day.day, 4, tzinfo=UTC).timestamp()) * NS_PER_SECOND
    price = Decimal(close)
    return make_bar(
        start,
        timeframe_seconds=DAY,
        bar_end_ns=start + DAY * NS_PER_SECOND,
        open=price,
        high=price + 2,
        low=price - 2,
        close=price,
        volume=Decimal(volume),
        vwap=price,
    )


def ns(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()) * NS_PER_SECOND


RAW_DAYS = [date(2020, 8, 27), date(2020, 8, 28), date(2020, 8, 31), date(2020, 9, 1)]


async def put_raw(factory: Factory, root: Path) -> list[Any]:
    bars = [daily(d, c) for d, c in zip(RAW_DAYS, ("400", "404", "100", "102"), strict=True)]
    await ingest_bars(
        factory,
        HistoricalBarStore(root),
        bars,
        now=NOW,
        request=IngestRequest(
            window_start_ns=ns(date(2020, 8, 27)), window_end_ns=ns(date(2020, 9, 3))
        ),
    )
    return bars


async def build(factory: Factory, root: Path, **kwargs: Any):  # type: ignore[no-untyped-def]
    return await build_split_adjusted_series(
        factory,
        HistoricalBarStore(root),
        instrument_id=AAPL,
        provider_id="alpaca",
        feed_id="iex",
        timeframe_seconds=DAY,
        start_ns=ns(date(2020, 8, 25)),
        end_ns=ns(date(2020, 9, 5)),
        now=kwargs.pop("now", NOW),
        **kwargs,
    )


def read(root: Path, mode: AdjustmentMode) -> list[Any]:
    return HistoricalBarStore(root).read_bars(
        provider_id="alpaca",
        feed_id="iex",
        timeframe_seconds=DAY,
        instrument_id=AAPL,
        start_ns=ns(date(2020, 8, 25)),
        end_ns=ns(date(2020, 9, 5)),
        adjustment_mode=mode,
    )


class TestTheAdjustedSeries:
    async def test_bars_before_the_split_are_adjusted_and_the_rest_are_not(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        raw = await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        result = await build(factory, tmp_path)

        assert (result.raw_bars, result.adjusted_bars, result.written, result.new) == (4, 2, 4, 4)
        assert result.splits_applied == ["fs-1 (x4 from 2020-08-31)"]
        adjusted = read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)
        assert [b.close for b in adjusted] == [
            Decimal(100),
            Decimal(101),
            Decimal(100),
            Decimal(102),
        ]
        assert [b.volume for b in adjusted] == [
            Decimal(4000),
            Decimal(4000),
            Decimal(1000),
            Decimal(1000),
        ]
        assert {b.revision for b in adjusted} == {1}
        assert all(b.aggregation_origin.value == "DERIVED_LOCAL" for b in adjusted)

        # RAW was only read: the very same bars come back, in their own series
        again = read(tmp_path, AdjustmentMode.RAW)
        assert [b.close for b in again] == [b.close for b in raw]
        assert [b.volume for b in again] == [b.volume for b in raw]
        assert {b.adjustment_mode for b in again} == {AdjustmentMode.RAW}

    async def test_the_adjusted_series_has_its_own_coverage(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        await build(factory, tmp_path)
        async with factory() as session:
            coverage = {
                mode: await repo.coverage_intervals(
                    session,
                    instrument_id=AAPL,
                    provider_id="alpaca",
                    feed_id="iex",
                    data_kind="bars",
                    timeframe_seconds=DAY,
                    adjustment_mode=mode,
                )
                for mode in ("RAW", "DERIVED_CUSTOM", "SPLIT_ADJUSTED")
            }
        assert coverage["RAW"] and coverage["DERIVED_CUSTOM"] and coverage["SPLIT_ADJUSTED"] == []

    async def test_rebuilding_with_nothing_new_writes_nothing(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        await build(factory, tmp_path)
        again = await build(factory, tmp_path, now=NOW + timedelta(days=1))
        assert (again.written, again.new, again.revised, again.unchanged) == (0, 0, 0, 4)
        assert {b.revision for b in read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)} == {1}

    async def test_a_new_split_revises_only_the_bars_it_changes(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        await build(factory, tmp_path)
        second = {
            **FORWARD,
            "id": "fs-2",
            "new_rate": 2,
            "ex_date": "2020-09-01",
            "process_date": "2020-09-01",
        }
        await store(factory, page(forward_splits=[second]), at=NOW + timedelta(days=1))
        result = await build(factory, tmp_path, now=NOW + timedelta(days=1))
        # the 9/1 bar is on the ex-date of the second split, so only the three before it change
        assert (result.revised, result.unchanged, result.new) == (3, 1, 0)
        adjusted = read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)
        assert [b.close for b in adjusted] == [
            Decimal(50),
            Decimal("50.5"),
            Decimal(50),
            Decimal(102),
        ]
        assert [b.revision for b in adjusted] == [2, 2, 2, 1]

    async def test_a_reverse_split_multiplies_the_earlier_prices(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        reverse = {
            "id": "rs-1",
            "symbol": "AAPL",
            "old_cusip": "a",
            "new_cusip": "b",
            "new_rate": 1,
            "old_rate": 10,
            "process_date": "2020-08-31",
            "ex_date": "2020-08-31",
        }
        await store(factory, page(reverse_splits=[reverse]))
        await build(factory, tmp_path)
        adjusted = read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)
        assert [b.close for b in adjusted][:2] == [Decimal(4000), Decimal(4040)]
        assert [b.volume for b in adjusted][:2] == [Decimal(100), Decimal(100)]

    async def test_known_at_leaves_out_an_action_this_system_had_not_yet_seen(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]), at=NOW)
        result = await build(factory, tmp_path, known_at=NOW - timedelta(days=1))
        assert result.splits_applied == [] and result.adjusted_bars == 0
        assert [b.close for b in read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)] == [
            Decimal(400),
            Decimal(404),
            Decimal(100),
            Decimal(102),
        ]
        later = await build(factory, tmp_path, known_at=NOW, now=NOW + timedelta(days=1))
        assert later.splits_applied == ["fs-1 (x4 from 2020-08-31)"] and later.revised == 2

    async def test_actions_that_are_not_splits_are_reported_not_applied(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        await store(factory, page(cash_dividends=[DIVIDEND]))
        result = await build(factory, tmp_path)
        assert result.adjusted_bars == 0 and result.not_applied == {"CASH_DIVIDEND": 1}
        assert any("splits only" in n for n in result.notes)
        assert [b.close for b in read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)][0] == Decimal(400)

    async def test_a_split_that_cannot_be_applied_is_named_and_skipped(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await put_raw(factory, tmp_path)
        broken = {**FORWARD, "old_rate": 0}
        await store(factory, page(forward_splits=[broken]))
        result = await build(factory, tmp_path)
        assert result.adjusted_bars == 0 and any(n.startswith("fs-1:") for n in result.notes)

    async def test_with_no_raw_bars_there_is_nothing_to_adjust(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await store(factory, page(forward_splits=[FORWARD]))
        result = await build(factory, tmp_path)
        assert (result.raw_bars, result.written) == (0, 0)
        assert any("no RAW bars" in n for n in result.notes)


# -- the commands --------------------------------------------------------------------------------
class _Captured(Exception):
    def __init__(self, work: Any) -> None:
        self.work = work


def capture(monkeypatch: pytest.MonkeyPatch, command: Any, **arguments: Any) -> Any:
    def stop(work: Any) -> Any:
        raise _Captured(work)

    monkeypatch.setattr(cli, "_with_factory", stop)
    try:
        command(argparse.Namespace(json=True, **arguments))
    except _Captured as captured:
        return captured.work
    raise AssertionError("the command did not use _with_factory")


class TestTheRefreshCommand:
    ARGS = {"symbols": "aapl, msft", "start": "2020-08-01", "end": "2020-09-30"}

    async def test_without_execute_it_reports_and_contacts_nothing(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        await store(factory, page(forward_splits=[FORWARD]))
        monkeypatch.setattr(
            cli, "_corporate_action_source", lambda: pytest.fail("a dry run must not build one")
        )
        work = capture(monkeypatch, cli._cmd_corporate_actions_refresh, execute=False, **self.ARGS)
        report = await work(factory, tmp_path)
        assert report["symbols"] == ["AAPL", "MSFT"] and report["stored_actions_in_range"] == 1
        assert report["mutated"] is False

    async def test_execute_stores_commits_and_closes_the_client(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        source = FakeSource(page(forward_splits=[FORWARD]))
        monkeypatch.setattr(cli, "_corporate_action_source", lambda: source)
        work = capture(monkeypatch, cli._cmd_corporate_actions_refresh, execute=True, **self.ARGS)
        report = await work(factory, tmp_path)
        assert report["inserted"] == 1 and report["mutated"] is True and source.closed == 1
        assert (await row(factory, "fs-1")).instrument_id == AAPL  # committed

    async def test_a_failed_run_stores_nothing_and_says_why(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        down = ProviderError("alpaca_corporate_actions", ProviderErrorCategory.AUTH, "refused")
        source = FakeSource(page("t", forward_splits=[FORWARD]), down)
        monkeypatch.setattr(cli, "_corporate_action_source", lambda: source)
        work = capture(monkeypatch, cli._cmd_corporate_actions_refresh, execute=True, **self.ARGS)
        report = await work(factory, tmp_path)
        assert report["error"] and report["mutated"] is False and source.closed == 1
        async with factory() as session:
            count = (
                await session.execute(select(func.count()).select_from(CorporateActionRow))
            ).scalar_one()
        assert count == 0

    def test_bad_arguments_are_refused_before_anything_runs(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def run(**overrides: Any) -> int:
            arguments = {**self.ARGS, "execute": False, "json": True, **overrides}
            return cli._cmd_corporate_actions_refresh(argparse.Namespace(**arguments))

        assert run(start="soon") == 2 and "dates" in capsys.readouterr().out
        assert run(start="2021-01-01", end="2020-01-01") == 2 and "after" in capsys.readouterr().out
        assert run(symbols=" , ") == 2 and "no symbol" in capsys.readouterr().out

    def test_execute_without_keys_says_so_and_runs_nothing(
        self, capsys: pytest.CaptureFixture[str], no_alpaca_keys: None
    ) -> None:
        arguments = {**self.ARGS, "execute": True, "json": True}
        assert cli._cmd_corporate_actions_refresh(argparse.Namespace(**arguments)) == 2
        assert "Alpaca keys are not configured" in capsys.readouterr().out

    def test_the_source_needs_both_keys_and_never_shows_them(
        self, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert cli._corporate_action_source() is None
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        assert cli._corporate_action_source() is None  # one key is not enough
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        source = cli._corporate_action_source()
        assert source is not None and KEY_ID not in repr(source) and SECRET not in repr(source)

    def test_the_human_report_names_what_was_stored(
        self,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
        no_alpaca_keys: None,
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        report = {
            "pages": 2,
            "actions_returned": 3,
            "inserted": 2,
            "revised": 1,
            "unchanged": 0,
            "unmapped": 1,
            "warnings": ["w1"],
            "error": None,
        }
        monkeypatch.setattr(cli, "_with_factory", lambda work: report)
        arguments = {**self.ARGS, "execute": True, "json": False}
        assert cli._cmd_corporate_actions_refresh(argparse.Namespace(**arguments)) == 0
        lines = capsys.readouterr().out.splitlines()
        assert (
            lines[:6]
            == [
                "pages           2",
                "returned        3",
                "inserted        2",
                "revised         1",
                "unchanged       0",
                "unmapped        1",
            ]
            and lines[6] == "warning         w1"
        )
        failed = {**report, "error": "boom"}
        monkeypatch.setattr(cli, "_with_factory", lambda work: failed)
        assert cli._cmd_corporate_actions_refresh(argparse.Namespace(**arguments)) == 1
        assert "error           boom" in capsys.readouterr().out


class TestTheAdjustedSeriesCommand:
    def args(self, **overrides: Any) -> dict[str, Any]:
        return {
            "instrument": str(AAPL),
            "timeframe": DAY,
            "start": "2020-08-25",
            "end": "2020-09-05",
            "known_at": None,
            "execute": False,
            **overrides,
        }

    async def test_without_execute_it_lists_the_splits_and_writes_nothing(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD], cash_dividends=[DIVIDEND]))
        work = capture(monkeypatch, cli._cmd_adjusted_series, **self.args())
        report = await work(factory, tmp_path)
        assert report["source"] == "alpaca/iex" and report["mutated"] is False
        assert report["splits_known"] == [
            {"action_id": "fs-1", "effective_date": "2020-08-31", "ratio": "4"}
        ]
        assert read(tmp_path, AdjustmentMode.DERIVED_CUSTOM) == []

    async def test_execute_derives_and_stores_the_series(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]))
        work = capture(monkeypatch, cli._cmd_adjusted_series, **self.args(execute=True))
        report = await work(factory, tmp_path)
        assert (report["raw_bars"], report["adjusted_bars"], report["written"]) == (4, 2, 4)
        assert report["mutated"] is True
        assert len(read(tmp_path, AdjustmentMode.DERIVED_CUSTOM)) == 4

    async def test_known_at_reaches_the_builder(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        await put_raw(factory, tmp_path)
        await store(factory, page(forward_splits=[FORWARD]), at=NOW)
        work = capture(
            monkeypatch, cli._cmd_adjusted_series, **self.args(execute=True, known_at="2026-01-01")
        )
        assert (await work(factory, tmp_path))["adjusted_bars"] == 0

    async def test_without_a_source_it_says_why(
        self,
        factory: Factory,
        tmp_path: Path,
        no_alpaca_keys: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await seed(factory)  # an equity and no Alpaca keys: no provider serves it
        work = capture(monkeypatch, cli._cmd_adjusted_series, **self.args())
        assert "error" in await work(factory, tmp_path)

    def test_bad_arguments_are_refused(self, capsys: pytest.CaptureFixture[str]) -> None:
        def run(**overrides: Any) -> int:
            return cli._cmd_adjusted_series(argparse.Namespace(json=True, **self.args(**overrides)))

        assert run(instrument="nope") == 2 and "UUID" in capsys.readouterr().out
        assert run(start="2021-01-01", end="2020-01-01") == 2
        assert "before" in capsys.readouterr().out

    def test_the_commands_are_registered(self) -> None:
        parser = argparse.ArgumentParser()
        cli.register(parser.add_subparsers(dest="command"))
        refresh = parser.parse_args(
            [
                "market-data",
                "corporate-actions-refresh",
                "--symbols",
                "AAPL",
                "--start",
                "2020-01-01",
                "--end",
                "2020-02-01",
            ]
        )
        assert (refresh.func, refresh.execute) == (cli._cmd_corporate_actions_refresh, False)
        adjusted = parser.parse_args(
            [
                "market-data",
                "adjusted-series",
                "--instrument",
                str(AAPL),
                "--timeframe",
                "86400",
                "--start",
                "2020-01-01",
                "--end",
                "2020-02-01",
                "--known-at",
                "2020-03-01",
            ]
        )
        assert (adjusted.func, adjusted.execute, adjusted.known_at) == (
            cli._cmd_adjusted_series,
            False,
            "2020-03-01",
        )
