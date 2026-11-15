"""Coinbase / ECB / Treasury through the real pipeline (M3 tests 017-022)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentIdentifier,
    InstrumentSearchDocument,
    ProviderInstrument,
    Venue,
)
from trading_platform.instruments.resolution import ResolutionState, resolve_symbol
from trading_platform.instruments.search import InstrumentSearchService
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.reference_sources import (
    COINBASE_SOURCE_ID,
    ECB_SOURCE_ID,
    TREASURY_SOURCE_ID,
)

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)


def _product(base: str, quote: str, **kw: object) -> dict:  # type: ignore[type-arg]
    return {
        "product_id": f"{base}-{quote}",
        "base_currency_id": base,
        "quote_currency_id": quote,
        "base_name": base.title(),
        "status": "online",
        "trading_disabled": False,
        "product_type": "SPOT",
        **kw,
    }


def _coinbase(*extra: dict) -> bytes:  # type: ignore[type-arg]
    products = [_product("BTC", "USD"), _product("BTC", "USDC"), _product("BTC", "USDT")]
    products += [_product(f"A{i}", "USD") for i in range(20)]
    return json.dumps({"products": products + list(extra)}).encode()


def _ecb() -> bytes:
    header = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX"
    currencies = ["USD", "JPY", "GBP", "CHF", "TRY", "AUD", "CAD", "SEK", "NOK", "PLN"]
    rows = [f"EXR.D.{c}.EUR.SP00.A,D,{c},EUR,SP00,A" for c in currencies]
    return ("\n".join([header, *rows]) + "\n").encode()


def _treasury(*extra: dict) -> bytes:  # type: ignore[type-arg]
    rows = [
        {
            "cusip": "91282CJL6",
            "security_type": "Note",
            "security_term": "10-Year",
            "auction_date": "2026-01-10",
            "maturity_date": "2036-02-15",
        },
        {
            "cusip": "91282CJL6",
            "security_type": "Note",
            "security_term": "9-Year 10-Month",
            "auction_date": "2026-03-12",
            "maturity_date": "2036-02-15",
            "reopening": "Yes",
        },
        {
            "cusip": "912797OLD",
            "security_type": "Bill",
            "security_term": "26-Week",
            "auction_date": "2026-01-05",
            "maturity_date": "2026-07-09",
        },
    ]
    rows += [
        {
            "cusip": f"9128{i:05d}",
            "security_type": "Bond",
            "security_term": "30-Year",
            "auction_date": "2026-02-01",
            "maturity_date": "2056-02-15",
        }
        for i in range(10)
    ]
    return json.dumps({"data": rows + list(extra)}).encode()


async def _import(factory: Factory, root: Path, source: str, data: bytes, day: int = 0):  # type: ignore[no-untyped-def]
    at = T0 + timedelta(days=day)
    snap = RawSnapshot(source, "file:///r", data, at, "r.dat")
    return await refresh_from_snapshot(factory, SnapshotStore(root), source, snap, now=at)


async def _by_symbol(factory: Factory, symbol: str) -> Instrument:
    async with factory() as session:
        query = select(Instrument).where(Instrument.display_symbol == symbol)
        return (await session.execute(query)).scalar_one()


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_coinbase_products_are_distinct_pairs_on_a_provider_venue(
    factory: Factory, tmp_path: Path
) -> None:
    result = await _import(factory, tmp_path, COINBASE_SOURCE_ID, _coinbase())
    assert result.applied and result.plan is not None and result.plan["created"] == 23

    usd = await _by_symbol(factory, "BTC-USD")
    usdc = await _by_symbol(factory, "BTC-USDC")
    usdt = await _by_symbol(factory, "BTC-USDT")
    assert len({usd.instrument_id, usdc.instrument_id, usdt.instrument_id}) == 3  # 018
    assert (usd.instrument_type, usd.base_currency, usd.quote_currency) == (
        "CRYPTO_SPOT_PAIR",
        "BTC",
        "USD",
    )
    async with factory() as session:
        venue = await session.get(Venue, usd.primary_venue_id)
        assert venue is not None and venue.mic is None and venue.name == "Coinbase"
        identifiers = (
            (
                await session.execute(
                    select(InstrumentIdentifier).where(
                        InstrumentIdentifier.instrument_id == usd.instrument_id
                    )
                )
            )
            .scalars()
            .all()
        )
        provider = (
            await session.execute(
                select(ProviderInstrument).where(
                    ProviderInstrument.instrument_id == usd.instrument_id
                )
            )
        ).scalar_one()
    assert [(i.id_type, i.id_value) for i in identifiers] == [("COINBASE_PRODUCT_ID", "BTC-USD")]
    assert provider.provider_id == "coinbase" and provider.tradable is True


async def test_coinbase_pairs_are_searchable_and_resolve_by_any_spelling(
    factory: Factory, tmp_path: Path
) -> None:
    await _import(factory, tmp_path, COINBASE_SOURCE_ID, _coinbase())
    async with factory() as session:
        hits = await InstrumentSearchService(session).search("btc usdc")
        assert hits and hits[0].primary_symbol == "BTC-USDC"
        resolved = await resolve_symbol(session, "btc/usd")
        assert resolved.state is ResolutionState.RESOLVED
    assert await _count(factory, InstrumentSearchDocument) == await _count(factory, Instrument)


async def test_coinbase_refresh_updates_status_without_duplicates(
    factory: Factory, tmp_path: Path
) -> None:
    await _import(factory, tmp_path, COINBASE_SOURCE_ID, _coinbase())
    before = await _count(factory, Instrument)
    offline = _coinbase()
    offline = offline.replace(
        b'"product_id": "BTC-USD", "base_currency_id": "BTC", "quote_currency_id": "USD", '
        b'"base_name": "Btc", "status": "online"',
        b'"product_id": "BTC-USD", "base_currency_id": "BTC", "quote_currency_id": "USD", '
        b'"base_name": "Btc", "status": "offline"',
    )
    result = await _import(factory, tmp_path, COINBASE_SOURCE_ID, offline, 1)
    assert result.plan is not None and result.plan["updated"] == 1 and result.plan["created"] == 0
    assert (await _by_symbol(factory, "BTC-USD")).lifecycle_status == "INACTIVE"
    assert await _count(factory, Instrument) == before
    async with factory() as session:
        provider = (
            await session.execute(
                select(ProviderInstrument).where(ProviderInstrument.provider_symbol == "BTC-USD")
            )
        ).scalar_one()
    assert provider.tradable is False and provider.provider_status == "offline"


async def test_ecb_creates_reference_pairs_that_are_not_tradable(
    factory: Factory, tmp_path: Path
) -> None:
    result = await _import(factory, tmp_path, ECB_SOURCE_ID, _ecb())
    assert result.applied and result.plan is not None and result.plan["created"] == 10
    usd = await _by_symbol(factory, "EUR/USD")
    assert usd.instrument_type == "FX_REFERENCE_PAIR" and usd.primary_venue_id is None
    assert (usd.base_currency, usd.quote_currency) == ("EUR", "USD")
    async with factory() as session:
        provider = (
            await session.execute(
                select(ProviderInstrument).where(
                    ProviderInstrument.instrument_id == usd.instrument_id
                )
            )
        ).scalar_one()
        assert provider.provider_id == "ecb" and provider.tradable is False
        assert (await resolve_symbol(session, "EURUSD")).state is ResolutionState.RESOLVED
    again = await _import(factory, tmp_path, ECB_SOURCE_ID, _ecb(), 1)
    assert not again.applied and await _count(factory, Instrument) == 10


async def test_treasury_reopenings_are_one_security_and_matured_ones_are_marked(
    factory: Factory, tmp_path: Path
) -> None:
    result = await _import(factory, tmp_path, TREASURY_SOURCE_ID, _treasury())
    assert result.applied and result.plan is not None and result.plan["created"] == 12
    note = await _by_symbol(factory, "91282CJL6")
    assert note.instrument_type == "TREASURY_NOTE" and note.lifecycle_status == "ACTIVE"
    assert "9-Year 10-Month" in note.display_name
    assert str(note.maturity_date) == "2036-02-15"
    bill = await _by_symbol(factory, "912797OLD")
    assert bill.instrument_type == "TREASURY_BILL" and bill.lifecycle_status == "MATURED"
    async with factory() as session:
        cusips = (
            (
                await session.execute(
                    select(InstrumentIdentifier).where(InstrumentIdentifier.id_type == "CUSIP")
                )
            )
            .scalars()
            .all()
        )
        assert len({c.id_value for c in cusips}) == len(cusips) == 12
        resolved = await resolve_symbol(session, "91282CJL6")
        assert resolved.state is ResolutionState.RESOLVED


async def test_a_later_auction_of_a_known_cusip_creates_nothing_new(
    factory: Factory, tmp_path: Path
) -> None:
    await _import(factory, tmp_path, TREASURY_SOURCE_ID, _treasury())
    before = await _count(factory, Instrument)
    reopening = {
        "cusip": "91282CJL6",
        "security_type": "Note",
        "security_term": "9-Year 8-Month",
        "auction_date": "2026-05-12",
        "maturity_date": "2036-02-15",
        "reopening": "Yes",
    }
    result = await _import(factory, tmp_path, TREASURY_SOURCE_ID, _treasury(reopening), 1)
    assert result.plan is not None and result.plan["created"] == 0
    assert await _count(factory, Instrument) == before
    assert "9-Year 8-Month" in (await _by_symbol(factory, "91282CJL6")).display_name


async def test_reference_instruments_never_touch_nasdaq_listings_or_each_other(
    factory: Factory, tmp_path: Path
) -> None:
    await _import(factory, tmp_path, COINBASE_SOURCE_ID, _coinbase())
    await _import(factory, tmp_path, ECB_SOURCE_ID, _ecb(), 1)
    await _import(factory, tmp_path, TREASURY_SOURCE_ID, _treasury(), 2)
    async with factory() as session:
        sources = {
            row[0]
            for row in (await session.execute(select(InstrumentAlias.source_id).distinct())).all()
        }
    assert sources == {COINBASE_SOURCE_ID, ECB_SOURCE_ID, TREASURY_SOURCE_ID}
    assert await _count(factory, Instrument) == 23 + 10 + 12


async def test_dry_run_writes_nothing(factory: Factory, tmp_path: Path) -> None:
    at = T0
    snap = RawSnapshot(ECB_SOURCE_ID, "file:///r", _ecb(), at, "r.csv")
    dry = await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), ECB_SOURCE_ID, snap, now=at, dry_run=True
    )
    assert not dry.applied and dry.plan and dry.plan["created"] == 10
    assert await _count(factory, Instrument) == 0


async def test_refresh_fetches_the_three_sources_from_their_configured_hosts(
    factory: Factory, tmp_path: Path
) -> None:
    import httpx

    from tests.integration.test_instrument_refresh_postgres import CONFIG, _fetcher
    from trading_platform.instruments.master_service import refresh_sources

    def routes(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "api.coinbase.com":
            return httpx.Response(200, content=_coinbase())
        if host == "data-api.ecb.europa.eu":
            return httpx.Response(200, content=_ecb())
        if host == "api.fiscaldata.treasury.gov":
            return httpx.Response(200, content=_treasury())
        return httpx.Response(404)

    fetcher, seen = _fetcher(routes)
    sources = [COINBASE_SOURCE_ID, ECB_SOURCE_ID, TREASURY_SOURCE_ID]
    outcomes = await refresh_sources(
        factory, SnapshotStore(tmp_path), fetcher, CONFIG, sources, now=T0
    )
    assert [o.status for o in outcomes] == ["OK", "OK", "OK"]
    assert {r.url.host for r in seen} == {
        "api.coinbase.com",
        "data-api.ecb.europa.eu",
        "api.fiscaldata.treasury.gov",
    }
    assert await _count(factory, Instrument) == 23 + 10 + 12
