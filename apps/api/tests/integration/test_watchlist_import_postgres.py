"""Watchlist import resolution + export against a real PostgreSQL (M3.12.9)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.core.clock import FrozenClock
from trading_platform.db.models.user import User
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentIdentifier,
    Issuer,
    IssuerIdentifier,
    IssuerInstrumentLink,
    ProviderInstrument,
    Venue,
)
from trading_platform.watchlists import portability as p
from trading_platform.watchlists.import_service import gather_export, import_watchlists
from trading_platform.watchlists.models import Watchlist, WatchlistItem
from trading_platform.watchlists.service import WatchlistService

NOW = datetime(2026, 9, 21, 9, 0, tzinfo=UTC)
CLOCK = FrozenClock(NOW)


async def _seed(factory: Factory) -> dict[str, uuid.UUID]:
    """AAPL (Nasdaq, CUSIP, CIK), Berkshire A/B (shared CIK, NYSE), a symbol that exists
    on two venues (DUP), and an Alpaca-mapped instrument."""

    ids: dict[str, uuid.UUID] = {}
    async with factory() as session:
        venues = {}
        for mic in ("XNAS", "XNYS"):
            venue = Venue(
                mic=mic, name=mic, lifecycle_status="ACTIVE", source_id="t", source_observed_at=NOW
            )
            session.add(venue)
            await session.flush()
            venues[mic] = venue.venue_id

        async def instrument(
            key: str, symbol: str, name: str, mic: str, kind: str = "EQUITY_COMMON"
        ):
            row = Instrument(
                instrument_type=kind,
                display_symbol=symbol,
                display_name=name,
                primary_venue_id=venues[mic],
                lifecycle_status="ACTIVE",
                classification_source="t",
                classification_confidence=1,
            )
            session.add(row)
            await session.flush()
            session.add(
                InstrumentAlias(
                    instrument_id=row.instrument_id,
                    alias_type="LISTING_SYMBOL",
                    alias_value=symbol,
                    normalized_alias=symbol.upper(),
                    venue_id=venues[mic],
                    source_id="t",
                )
            )
            ids[key] = row.instrument_id

        await instrument("aapl", "AAPL", "Apple Inc.", "XNAS")
        await instrument("brka", "BRK.A", "Berkshire A", "XNYS")
        await instrument("brkb", "BRK.B", "Berkshire B", "XNYS")
        await instrument("dup_nyse", "DUP", "Dup NYSE", "XNYS")
        await instrument("dup_nasdaq", "DUP", "Dup Nasdaq", "XNAS")
        await instrument("alp", "ALPX", "Alpaca mapped", "XNAS")

        session.add(
            InstrumentIdentifier(
                instrument_id=ids["aapl"], id_type="CUSIP", id_value="037833100", source_id="t"
            )
        )
        berkshire = Issuer(legal_name="Berkshire", normalized_name="berkshire")
        apple = Issuer(legal_name="Apple", normalized_name="apple")
        session.add_all([berkshire, apple])
        await session.flush()
        session.add_all(
            [
                IssuerIdentifier(
                    issuer_id=berkshire.issuer_id,
                    id_type="SEC_CIK",
                    id_value="0001067983",
                    source_id="sec",
                ),
                IssuerIdentifier(
                    issuer_id=apple.issuer_id,
                    id_type="SEC_CIK",
                    id_value="0000320193",
                    source_id="sec",
                ),
                IssuerInstrumentLink(
                    issuer_id=berkshire.issuer_id,
                    instrument_id=ids["brka"],
                    relationship_type="ISSUER",
                ),
                IssuerInstrumentLink(
                    issuer_id=berkshire.issuer_id,
                    instrument_id=ids["brkb"],
                    relationship_type="ISSUER",
                ),
                IssuerInstrumentLink(
                    issuer_id=apple.issuer_id, instrument_id=ids["aapl"], relationship_type="ISSUER"
                ),
                ProviderInstrument(
                    instrument_id=ids["alp"],
                    provider_id="alpaca",
                    provider_symbol="ALPX",
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                ),
            ]
        )
        await session.commit()
    return ids


async def _user(factory: Factory, email: str) -> uuid.UUID:
    async with factory() as session:
        user = User(email=email, password_hash="x", updated_at=NOW)
        session.add(user)
        await session.commit()
        return user.id


def _lists(*items: p.ImportedItem, name: str = "Imported") -> list[p.ImportedList]:
    return [p.ImportedList(name=name, items=list(items))]


async def test_resolution_order_and_methods(factory: Factory) -> None:
    ids = await _seed(factory)
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        report = await import_watchlists(
            session,
            CLOCK,
            owner,
            _lists(
                p.ImportedItem(instrument_id=ids["aapl"], row=1),  # 1 local uuid
                p.ImportedItem(cusip="037833100", row=2),  # 2 stable id (duplicate of #1)
                p.ImportedItem(sec_cik="1067983", symbol="BRK.B", market_mic="XNYS", row=3),
                p.ImportedItem(symbol="ALPX", market_mic="XNAS", row=4),  # 3 symbol+venue
                p.ImportedItem(provider_hint="alpaca:ALPX", row=5),  # 4 (dup of #4)
                p.ImportedItem(symbol="NOPE", market_mic="XNAS", row=6),  # 5 unresolved
            ),
            dry_run=True,
        )
    entry = report.lists[0]
    methods = {row["row"]: row["method"] for row in entry.would_add}
    assert methods == {1: "local_uuid", 3: "external_identifier", 4: "symbol_and_market"}
    assert {row["row"] for row in entry.already_present} == {2, 5}
    assert [row["row"] for row in entry.unresolved] == [6]
    assert entry.would_create is True
    assert report.totals() == {
        "would_create": 1,
        "would_add": 3,
        "already_present": 2,
        "ambiguous": 0,
        "unresolved": 1,
    }


async def test_ambiguity_is_reported_never_guessed(factory: Factory) -> None:
    ids = await _seed(factory)
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        report = await import_watchlists(
            session,
            CLOCK,
            owner,
            _lists(
                # one CIK -> two share classes and nothing to narrow with
                p.ImportedItem(sec_cik="0001067983", row=1),
                # same ticker on two venues, no venue given
                p.ImportedItem(symbol="DUP", row=2),
                # venue narrows it to one
                p.ImportedItem(symbol="DUP", market_mic="XNYS", row=3),
            ),
            dry_run=True,
        )
    entry = report.lists[0]
    assert {row["row"] for row in entry.ambiguous} == {1, 2}
    ambiguous_cik = next(r for r in entry.ambiguous if r["row"] == 1)
    assert set(ambiguous_cik["candidates"]) == {str(ids["brka"]), str(ids["brkb"])}
    assert [r["instrument_id"] for r in entry.would_add] == [str(ids["dup_nyse"])]


async def test_never_matches_on_name_alone(factory: Factory) -> None:
    await _seed(factory)
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        report = await import_watchlists(
            session,
            CLOCK,
            owner,
            _lists(
                p.ImportedItem(name="Apple Inc.", row=1), p.ImportedItem(name="Dup NYSE", row=2)
            ),
            dry_run=True,
        )
    assert report.totals()["would_add"] == 0
    assert len(report.lists[0].unresolved) == 2


async def test_dry_run_writes_nothing_and_apply_matches_the_dry_run(factory: Factory) -> None:
    ids = await _seed(factory)
    owner = await _user(factory, "a@example.com")
    items = _lists(
        p.ImportedItem(instrument_id=ids["aapl"], note="core", row=1),
        p.ImportedItem(symbol="ALPX", market_mic="XNAS", row=2),
        p.ImportedItem(symbol="NOPE", market_mic="XNAS", row=3),
    )
    async with factory() as session:
        dry = await import_watchlists(session, CLOCK, owner, items, dry_run=True)
        await session.rollback()
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Watchlist))
        ).scalar_one() == 0

    async with factory() as session:
        applied = await import_watchlists(session, CLOCK, owner, items, dry_run=False)
        await session.commit()
    assert applied.totals() == dry.totals()
    async with factory() as session:
        view = (await WatchlistService(session, CLOCK).list_watchlists(owner))[0]
        detail = await WatchlistService(session, CLOCK).get(owner, view.watchlist_id)
    assert [i.symbol for i in detail.items] == ["AAPL", "ALPX"]  # order preserved
    assert detail.items[0].note == "core"

    # importing the same file again is a no-op merge into the existing list
    async with factory() as session:
        again = await import_watchlists(session, CLOCK, owner, items, dry_run=False)
        await session.commit()
    assert again.lists[0].would_create is False
    assert again.totals()["would_add"] == 0 and again.totals()["already_present"] == 2
    async with factory() as session:
        count = (
            await session.execute(select(func.count()).select_from(WatchlistItem))
        ).scalar_one()
    assert count == 2


async def test_invalid_list_name_is_reported_not_dropped(factory: Factory) -> None:
    await _seed(factory)
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        report = await import_watchlists(
            session,
            CLOCK,
            owner,
            [p.ImportedList(name="bad\x00name", items=[p.ImportedItem(symbol="AAPL", row=1)])],
            dry_run=False,
        )
        await session.commit()
    assert report.lists[0].error is not None
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Watchlist))
        ).scalar_one() == 0


async def test_export_then_import_into_another_users_account(factory: Factory) -> None:
    """Round trip: a list exported by one user re-imports for another by UUID."""

    ids = await _seed(factory)
    alice = await _user(factory, "a@example.com")
    bob = await _user(factory, "b@example.com")
    async with factory() as session:
        service = WatchlistService(session, CLOCK)
        wl = await service.create(alice, "Core")
        await service.add_item(alice, wl.watchlist_id, ids["aapl"], note="=cmd")
        await service.add_item(alice, wl.watchlist_id, ids["brkb"])
        await session.commit()

    async with factory() as session:
        exported = await gather_export(session, alice)
    assert [i.symbol for i in exported[0].items] == ["AAPL", "BRK.B"]
    assert exported[0].items[0].cusip == "037833100"
    assert exported[0].items[0].sec_cik == "0000320193"
    assert exported[0].items[0].position == 1

    csv_text = p.export_csv(exported)
    assert "'=cmd" in csv_text  # formula-injection guard on the note
    parsed = p.parse_csv_import(csv_text.encode())
    async with factory() as session:
        report = await import_watchlists(session, CLOCK, bob, parsed, dry_run=False)
        await session.commit()
    assert report.totals()["would_add"] == 2 and report.totals()["unresolved"] == 0
    async with factory() as session:
        bobs = (await WatchlistService(session, CLOCK).list_watchlists(bob))[0]
        detail = await WatchlistService(session, CLOCK).get(bob, bobs.watchlist_id)
    assert detail.items[0].note == "=cmd"  # guard removed on the way back in
    # alice's list is untouched
    async with factory() as session:
        assert (await WatchlistService(session, CLOCK).list_watchlists(alice))[0].item_count == 2


@pytest.mark.parametrize("hostile", ["'; DROP TABLE instruments;--", "%", "_%", "\\"])
async def test_hostile_import_values_are_harmless(factory: Factory, hostile: str) -> None:
    await _seed(factory)
    owner = await _user(factory, "a@example.com")
    async with factory() as session:
        report = await import_watchlists(
            session,
            CLOCK,
            owner,
            _lists(
                p.ImportedItem(symbol=hostile, market_mic="XNAS", row=1),
                p.ImportedItem(cusip=hostile[:16], row=2),
                p.ImportedItem(provider_hint=f"alpaca:{hostile}", row=3),
            ),
            dry_run=True,
        )
    assert report.totals()["would_add"] == 0
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() == 6
