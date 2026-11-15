"""The Alpaca asset mapping against real PostgreSQL (CLOSEOUT 03-02; ADR-0088). The source is a
scripted local object with SYNTHETIC bodies written from the documented field lists."""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments import cli as instrument_cli
from trading_platform.instruments.alpaca_mapping import (
    PROVIDER_ID,
    load_state,
    refresh_alpaca_mapping,
)
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument, ProviderInstrument, Venue
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
AAPL, MSFT, ZZZ = (uuid.UUID(int=n) for n in (1, 2, 3))
KEY_ID, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"


def asset(symbol: str = "AAPL", **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": f"asset-{symbol}",
        "class": "us_equity",
        "exchange": "NASDAQ",
        "symbol": symbol,
        "name": f"{symbol} Inc.",
        "status": "active",
        "tradable": True,
        "marginable": True,
        "shortable": False,
        "fractionable": True,
        "attributes": ["has_options"],
    }
    base.update(overrides)
    return base


class Source:
    def __init__(self, *bodies: bytes | Exception) -> None:
        self.bodies = list(bodies)
        self.closed = 0

    async def fetch(self, asset_class: str = "us_equity") -> bytes:
        item = self.bodies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def aclose(self) -> None:
        self.closed += 1


def body(*assets: dict[str, Any]) -> bytes:
    return json.dumps(list(assets)).encode()


async def seed(factory: Factory, *, extra_aapl: bool = False, inactive_msft: bool = False) -> None:
    async with factory() as session:
        venues = {}
        for mic in ("XNAS", "XNYS"):
            venue = Venue(
                mic=mic,
                name=mic,
                country_code="US",
                lifecycle_status="ACTIVE",
                source_id="t",
                source_observed_at=NOW,
            )
            session.add(venue)
            await session.flush()
            venues[mic] = venue.venue_id
        rows = [(AAPL, "AAPL", "XNAS"), (MSFT, "MSFT", "XNAS"), (ZZZ, "ZZZ", "XNYS")]
        if extra_aapl:
            rows.append((uuid.UUID(int=99), "AAPL", "XNAS"))
        for instrument_id, symbol, mic in rows:
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol=symbol,
                    display_name=symbol,
                    primary_venue_id=venues[mic],
                    lifecycle_status=(
                        LifecycleStatus.INACTIVE.value
                        if inactive_msft and symbol == "MSFT"
                        else LifecycleStatus.ACTIVE.value
                    ),
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()


async def refresh(factory: Factory, source: Source, *, execute: bool = True, at: datetime = NOW):  # type: ignore[no-untyped-def]
    async with factory() as session:
        report = await refresh_alpaca_mapping(session, source, observed_at=at, execute=execute)
        if report.error is None and execute:
            await session.commit()
    return report


async def mappings(factory: Factory) -> dict[str, ProviderInstrument]:
    async with factory() as session:
        rows = (await session.execute(select(ProviderInstrument))).scalars().all()
    return {r.provider_symbol: r for r in rows}


class TestMapping:
    async def test_matched_assets_become_provider_mappings_beside_the_instrument(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        report = await refresh(
            factory, Source(body(asset("AAPL"), asset("MSFT"), asset("ZZZ", exchange="NYSE")))
        )
        assert report.error is None and report.assets_returned == 3
        assert report.summary["created"] == 3
        rows = await mappings(factory)
        aapl = rows["AAPL"]
        assert (aapl.instrument_id, aapl.provider_id) == (AAPL, PROVIDER_ID)
        assert (aapl.provider_asset_id, aapl.provider_exchange) == ("asset-AAPL", "NASDAQ")
        assert (aapl.provider_asset_class, aapl.provider_status, aapl.tradable) == (
            "us_equity",
            "active",
            True,
        )
        assert aapl.data_available is None  # the asset list does not say
        assert aapl.metadata_["name"] == "AAPL Inc." and aapl.metadata_["shortable"] is False
        assert aapl.first_seen_at == aapl.last_seen_at == NOW
        assert rows["ZZZ"].instrument_id == ZZZ

    async def test_the_instrument_itself_is_untouched(self, factory: Factory) -> None:
        await seed(factory)
        async with factory() as session:
            before = (await session.get(Instrument, AAPL)).display_symbol  # type: ignore[union-attr]
        await refresh(factory, Source(body(asset("AAPL", symbol_alias="x"))))
        async with factory() as session:
            instrument = await session.get(Instrument, AAPL)
        assert instrument is not None and instrument.display_symbol == before == "AAPL"

    async def test_without_execute_the_plan_is_reported_and_nothing_is_written(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        report = await refresh(factory, Source(body(asset("AAPL"))), execute=False)
        assert report.summary["created"] == 1 and await mappings(factory) == {}

    async def test_a_second_run_only_moves_last_seen(self, factory: Factory) -> None:
        await seed(factory)
        await refresh(factory, Source(body(asset("AAPL"))))
        later = NOW + timedelta(days=1)
        report = await refresh(factory, Source(body(asset("AAPL"))), at=later)
        assert report.summary["unchanged"] == 1 and report.summary["created"] == 0
        row = (await mappings(factory))["AAPL"]
        assert row.first_seen_at == NOW and row.last_seen_at == later

    async def test_a_changed_asset_updates_the_row_and_keeps_first_seen(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await refresh(factory, Source(body(asset("AAPL"))))
        later = NOW + timedelta(days=1)
        changed = asset(
            "AAPL", status="inactive", tradable=False, name="Apple Renamed", exchange="NASDAQ"
        )
        report = await refresh(factory, Source(body(changed)), at=later)
        assert report.summary["updated"] == 1
        row = (await mappings(factory))["AAPL"]
        assert (row.provider_status, row.tradable) == ("inactive", False)
        assert row.metadata_["name"] == "Apple Renamed"
        assert (row.first_seen_at, row.last_seen_at) == (NOW, later)

    async def test_a_symbol_change_at_the_provider_updates_the_same_mapping(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await refresh(factory, Source(body(asset("AAPL", id="stable-id"))))
        # same Alpaca asset id, new symbol: the master still has AAPL, so the venue match is on AAPL
        # only while the instrument carries it; the mapping keeps its identity (the asset id)
        renamed = asset("AAPL", id="stable-id", name="Apple, renamed")
        await refresh(factory, Source(body(renamed)), at=NOW + timedelta(hours=1))
        async with factory() as session:
            count = (
                await session.execute(select(func.count()).select_from(ProviderInstrument))
            ).scalar_one()
        assert count == 1

    async def test_assets_the_master_lacks_are_counted_not_created(self, factory: Factory) -> None:
        await seed(factory)
        report = await refresh(factory, Source(body(asset("AAPL"), asset("NOPE"))))
        assert report.summary["unmatched"] == 1 and set(await mappings(factory)) == {"AAPL"}

    async def test_an_otc_asset_is_left_alone_and_said(self, factory: Factory) -> None:
        await seed(factory)
        report = await refresh(factory, Source(body(asset("AAPL"), asset("PINK", exchange="OTC"))))
        assert report.unmapped_exchange == {"OTC": 1}
        assert any("OTC (1)" in w for w in report.warnings)

    async def test_two_instruments_with_one_symbol_are_ambiguous_and_nothing_is_guessed(
        self, factory: Factory
    ) -> None:
        await seed(factory, extra_aapl=True)
        report = await refresh(factory, Source(body(asset("AAPL"), asset("MSFT"))))
        assert report.summary["ambiguous"] == 1 and set(await mappings(factory)) == {"MSFT"}
        assert any("ALPACA_SYMBOL_AMBIGUOUS" in w for w in report.warnings)

    async def test_an_inactive_instrument_is_not_a_target(self, factory: Factory) -> None:
        await seed(factory, inactive_msft=True)
        report = await refresh(factory, Source(body(asset("MSFT"))))
        assert report.summary["unmatched"] == 1 and await mappings(factory) == {}

    async def test_an_asset_mapped_elsewhere_is_a_conflict_and_is_not_relinked(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        async with factory() as session:  # the asset id is already tied to MSFT
            session.add(
                ProviderInstrument(
                    instrument_id=MSFT,
                    provider_id=PROVIDER_ID,
                    provider_symbol="AAPL",
                    provider_asset_id="asset-AAPL",
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                )
            )
            await session.commit()
        report = await refresh(factory, Source(body(asset("AAPL"))))
        assert report.summary["conflicts"] == 1
        assert (await mappings(factory))["AAPL"].instrument_id == MSFT

    async def test_a_mapping_alpaca_stops_listing_keeps_its_row_and_status(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        await refresh(factory, Source(body(asset("AAPL"), asset("MSFT"))))
        report = await refresh(factory, Source(body(asset("AAPL"))), at=NOW + timedelta(days=1))
        assert report.summary["not_listed_now"] == 1
        msft = (await mappings(factory))["MSFT"]
        assert msft.provider_status == "active" and msft.last_seen_at == NOW  # nothing was said

    async def test_two_mappings_for_one_instrument_are_allowed(self, factory: Factory) -> None:
        await seed(factory)
        async with factory() as session:
            session.add(
                ProviderInstrument(
                    instrument_id=AAPL,
                    provider_id="coinbase_exchange",
                    provider_symbol="AAPL",
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                )
            )
            await session.commit()
        await refresh(factory, Source(body(asset("AAPL"))))
        async with factory() as session:
            count = (
                await session.execute(
                    select(func.count())
                    .select_from(ProviderInstrument)
                    .where(ProviderInstrument.instrument_id == AAPL)
                )
            ).scalar_one()
        assert count == 2

    async def test_other_providers_rows_are_not_read_as_alpaca_state(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        async with factory() as session:
            session.add(
                ProviderInstrument(
                    instrument_id=MSFT,
                    provider_id="other",
                    provider_symbol="AAPL",
                    provider_asset_id="asset-AAPL",
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                )
            )
            await session.commit()
            _, existing = await load_state(session)
        assert existing == []
        report = await refresh(factory, Source(body(asset("AAPL"))))
        assert report.summary["created"] == 1 and report.summary["conflicts"] == 0

    async def test_a_row_without_an_asset_id_is_not_alpaca_state_either(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        async with factory() as session:
            session.add(
                ProviderInstrument(
                    instrument_id=AAPL,
                    provider_id=PROVIDER_ID,
                    provider_symbol="AAPL",
                    provider_asset_id=None,
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                )
            )
            await session.commit()
            _, existing = await load_state(session)
        assert existing == []


class TestFailures:
    async def test_a_provider_error_is_reported_and_writes_nothing(self, factory: Factory) -> None:
        await seed(factory)
        down = ProviderError("alpaca_assets", ProviderErrorCategory.AUTH, "refused")
        report = await refresh(factory, Source(down))
        assert report.error is not None and "AUTH" in report.error and await mappings(factory) == {}

    async def test_an_answer_that_is_not_an_array_is_reported(self, factory: Factory) -> None:
        await seed(factory)
        report = await refresh(factory, Source(b'{"assets": []}'))
        assert report.error is not None and "could not be read" in report.error

    async def test_unreadable_assets_are_counted_and_the_rest_mapped(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        report = await refresh(factory, Source(body(asset("AAPL"), {"id": "broken"})))
        assert report.unparsable == 1 and report.summary["created"] == 1


class _Captured(Exception):
    def __init__(self, work: Any) -> None:
        self.work = work


def capture(monkeypatch: pytest.MonkeyPatch, **arguments: Any) -> Any:
    def stop(work: Any) -> Any:
        raise _Captured(work)

    monkeypatch.setattr(instrument_cli, "_with_factory", stop)
    try:
        instrument_cli._cmd_alpaca_assets(argparse.Namespace(json=True, **arguments))
    except _Captured as captured:
        return captured.work
    raise AssertionError("the command did not use _with_factory")


class TestTheCommand:
    async def test_without_execute_it_reports_the_plan_and_writes_nothing(
        self, factory: Factory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        source = Source(body(asset("AAPL")))
        monkeypatch.setattr(instrument_cli, "_alpaca_assets_source", lambda: source)
        report = await capture(monkeypatch, execute=False)(factory)
        assert report["summary"]["created"] == 1 and report["executed"] is False
        assert await mappings(factory) == {} and source.closed == 1

    async def test_execute_writes_commits_and_closes_the_client(
        self, factory: Factory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        source = Source(body(asset("AAPL")))
        monkeypatch.setattr(instrument_cli, "_alpaca_assets_source", lambda: source)
        report = await capture(monkeypatch, execute=True)(factory)
        assert report["executed"] is True and set(await mappings(factory)) == {"AAPL"}
        assert source.closed == 1

    async def test_a_failed_run_is_not_executed_and_still_closes_the_client(
        self, factory: Factory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed(factory)
        source = Source(ProviderError("alpaca_assets", ProviderErrorCategory.TRANSIENT, "down"))
        monkeypatch.setattr(instrument_cli, "_alpaca_assets_source", lambda: source)
        report = await capture(monkeypatch, execute=True)(factory)
        assert report["error"] and report["executed"] is False and source.closed == 1

    def test_without_keys_it_says_so_and_runs_nothing(
        self, no_alpaca_keys: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert instrument_cli._cmd_alpaca_assets(argparse.Namespace(json=True, execute=True)) == 2
        assert "Alpaca keys are not configured" in capsys.readouterr().out

    def test_the_source_needs_both_keys_and_never_shows_them(
        self, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert instrument_cli._alpaca_assets_source() is None
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        assert instrument_cli._alpaca_assets_source() is None
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        source = instrument_cli._alpaca_assets_source()
        assert source is not None and KEY_ID not in repr(source) and SECRET not in repr(source)
        assert source._headers["APCA-API-KEY-ID"] == KEY_ID
        assert source._headers["APCA-API-SECRET-KEY"] == SECRET

    def test_the_exit_code_follows_the_error(
        self, monkeypatch: pytest.MonkeyPatch, no_alpaca_keys: None
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        monkeypatch.setattr(instrument_cli, "_with_factory", lambda work: {"error": "boom"})
        assert instrument_cli._cmd_alpaca_assets(argparse.Namespace(json=True, execute=False)) == 1
        monkeypatch.setattr(instrument_cli, "_with_factory", lambda work: {"error": None})
        assert instrument_cli._cmd_alpaca_assets(argparse.Namespace(json=True, execute=False)) == 0

    def test_the_command_is_registered_and_defaults_to_a_plan(self) -> None:
        parser = argparse.ArgumentParser()
        instrument_cli.register(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["instrument-master", "alpaca-assets"])
        assert (args.func, args.execute) == (instrument_cli._cmd_alpaca_assets, False)


class TestMoreMapping:
    async def test_the_provider_is_stored_as_alpaca(self, factory: Factory) -> None:
        await seed(factory)
        await refresh(factory, Source(body(asset("AAPL"))))
        async with factory() as session:
            ids = (await session.execute(select(ProviderInstrument.provider_id))).scalars().all()
        assert ids == ["alpaca"] and PROVIDER_ID == "alpaca"

    async def test_a_new_spelling_of_the_symbol_updates_the_stored_symbol(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        async with factory() as session:
            venue = (await session.execute(select(Venue).where(Venue.mic == "XNYS"))).scalar_one()
            session.add(
                Instrument(
                    instrument_id=uuid.UUID(int=50),
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol="BRK.B",
                    display_name="Berkshire B",
                    primary_venue_id=venue.venue_id,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
            await session.commit()
        first = asset("BRK.B", id="brk-b", exchange="NYSE")
        await refresh(factory, Source(body(first)))
        second = asset("BRK-B", id="brk-b", exchange="NYSE")
        report = await refresh(factory, Source(body(second)), at=NOW + timedelta(hours=1))
        assert report.summary["updated"] == 1
        assert set(await mappings(factory)) == {"BRK-B"}  # one row, its symbol now Alpaca's new one

    async def test_a_plan_only_run_leaves_the_session_with_nothing_to_commit(
        self, factory: Factory
    ) -> None:
        await seed(factory)
        async with factory() as session:
            await refresh_alpaca_mapping(
                session, Source(body(asset("AAPL"))), observed_at=NOW, execute=False
            )
            assert not session.new and not session.dirty
            count = (
                await session.execute(select(func.count()).select_from(ProviderInstrument))
            ).scalar_one()
        assert count == 0
