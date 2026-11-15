"""resolve_symbol, instrument details and venues (M3.11.7) against a real PostgreSQL,
including the HTTP layer."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.instruments.enums import InstrumentType
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentIdentifier,
    InstrumentRedirect,
    InstrumentStatusEvent,
    Issuer,
    IssuerIdentifier,
    IssuerInstrumentLink,
    ProviderInstrument,
    Venue,
)
from trading_platform.instruments.resolution import (
    ResolutionState,
    get_instrument_details,
    resolve_symbol,
)
from trading_platform.instruments.search import normalize_symbol_text, rebuild_search_index

NOW = datetime(2026, 9, 21, 9, 0, tzinfo=UTC)


@dataclass
class Seed:
    aapl: uuid.UUID
    brkb: uuid.UUID
    dup_nyse: uuid.UUID
    dup_nasdaq: uuid.UUID
    oldco: uuid.UUID
    gone: uuid.UUID  # an id that only exists as a redirect source


async def _seed(factory: Factory) -> Seed:
    async with factory() as session:
        venues: dict[str, uuid.UUID] = {}
        for mic, country in (("XNAS", "US"), ("XNYS", "US")):
            venue = Venue(
                mic=mic,
                name=f"{mic} venue",
                country_code=country,
                lifecycle_status="ACTIVE",
                source_id="t",
                source_observed_at=NOW,
            )
            session.add(venue)
            await session.flush()
            venues[mic] = venue.venue_id

        async def make(symbol: str, name: str, mic: str, status: str = "ACTIVE") -> uuid.UUID:
            row = Instrument(
                instrument_type="EQUITY_COMMON",
                display_symbol=symbol,
                display_name=name,
                primary_venue_id=venues[mic],
                lifecycle_status=status,
                classification_source="name_rule",
                classification_confidence=0.9,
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
                    source_id="nasdaq_listed",
                    is_primary=True,
                )
            )
            return row.instrument_id

        aapl = await make("AAPL", "Apple Inc.", "XNAS")
        brkb = await make("BRK.B", "Berkshire B", "XNYS")
        dup_nyse = await make("DUP", "Dup NYSE", "XNYS")
        dup_nasdaq = await make("DUP", "Dup Nasdaq", "XNAS")
        oldco = await make("OLDCO", "Legacy", "XNYS", status="DELISTED")

        session.add(
            InstrumentAlias(
                instrument_id=brkb,
                alias_type="NASDAQ_SYMBOL",
                alias_value="BRK/B",
                normalized_alias="BRK.B",
                venue_id=venues["XNYS"],
                source_id="nasdaq_other_listed",
            )
        )
        session.add(
            InstrumentAlias(
                instrument_id=aapl,
                alias_type="FORMER_SYMBOL",
                alias_value="APPL",
                normalized_alias="APPL",
                venue_id=venues["XNAS"],
                source_id="t",
                valid_from=date(2000, 1, 1),
                valid_to=date(2001, 1, 1),
            )
        )
        session.add(
            InstrumentIdentifier(
                instrument_id=aapl, id_type="CUSIP", id_value="037833100", source_id="t"
            )
        )
        issuer = Issuer(legal_name="Apple Inc.", normalized_name="apple inc")
        session.add(issuer)
        await session.flush()
        session.add_all(
            [
                IssuerIdentifier(
                    issuer_id=issuer.issuer_id,
                    id_type="SEC_CIK",
                    id_value="0000320193",
                    source_id="sec",
                ),
                IssuerInstrumentLink(
                    issuer_id=issuer.issuer_id, instrument_id=aapl, relationship_type="ISSUER"
                ),
                ProviderInstrument(
                    instrument_id=aapl,
                    provider_id="alpaca",
                    provider_symbol="AAPL",
                    provider_asset_id="secret-asset-id",
                    provider_status="active",
                    tradable=True,
                    data_available=True,
                    metadata_={"raw": "payload-that-must-not-leak"},
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                ),
                InstrumentStatusEvent(
                    instrument_id=aapl,
                    event_type="FIRST_SEEN",
                    observed_at=NOW,
                    source_id="nasdaq_listed",
                ),
            ]
        )
        gone = uuid.uuid4()
        session.add(
            InstrumentRedirect(old_instrument_id=gone, new_instrument_id=aapl, reason="merge")
        )
        await session.flush()
        await rebuild_search_index(session, now=NOW)
        await session.commit()
        return Seed(aapl, brkb, dup_nyse, dup_nasdaq, oldco, gone)


async def test_resolve_symbol_states(factory: Factory) -> None:
    seed = await _seed(factory)
    async with factory() as session:
        resolved = await resolve_symbol(session, "aapl")
        assert (resolved.state, resolved.instrument_id) == (ResolutionState.RESOLVED, seed.aapl)

        # punctuation variants and alternate (Nasdaq) spellings resolve to the same UUID
        for text in ("BRK.B", "BRK-B", "brk/b", "BRK B"):
            assert (await resolve_symbol(session, text)).instrument_id == seed.brkb

        ambiguous = await resolve_symbol(session, "DUP")
        assert ambiguous.state is ResolutionState.AMBIGUOUS
        assert ambiguous.instrument_id is None
        assert {c.instrument_id for c in ambiguous.candidates} == {seed.dup_nyse, seed.dup_nasdaq}

        narrowed = await resolve_symbol(session, "DUP", market_mic="xnas")
        assert (narrowed.state, narrowed.instrument_id) == (
            ResolutionState.RESOLVED,
            seed.dup_nasdaq,
        )
        wrong_type = await resolve_symbol(session, "AAPL", instrument_type=InstrumentType.ETF)
        assert wrong_type.state is ResolutionState.NOT_FOUND

        inactive = await resolve_symbol(session, "OLDCO")
        assert inactive.state is ResolutionState.INACTIVE
        assert inactive.instrument_id == seed.oldco  # reported, never silently RESOLVED

        assert (await resolve_symbol(session, "NOPE")).state is ResolutionState.NOT_FOUND
        assert (await resolve_symbol(session, "   ")).state is ResolutionState.NOT_FOUND
        # a FORMER symbol is not a current identity
        assert (await resolve_symbol(session, "APPL")).state is ResolutionState.NOT_FOUND


async def test_resolution_uses_canonical_lifecycle_not_the_projection(factory: Factory) -> None:
    seed = await _seed(factory)
    async with factory() as session:
        row = await session.get(Instrument, seed.aapl)
        assert row is not None
        row.lifecycle_status = "DELISTED"  # projection still says ACTIVE until rebuilt
        await session.commit()
    async with factory() as session:
        assert (await resolve_symbol(session, "AAPL")).state is ResolutionState.INACTIVE


async def test_details_contain_identity_but_no_provider_secrets(factory: Factory) -> None:
    seed = await _seed(factory)
    async with factory() as session:
        details = await get_instrument_details(session, seed.aapl)
    assert details is not None
    assert (details.symbol, details.instrument_type) == ("AAPL", "EQUITY_COMMON")
    assert details.venue is not None and details.venue.mic == "XNAS"
    assert {a.alias_type for a in details.aliases} == {"LISTING_SYMBOL", "FORMER_SYMBOL"}
    assert [(i.id_type, i.value) for i in details.identifiers] == [("CUSIP", "037833100")]
    assert details.issuers[0].identifiers[0].value == "0000320193"
    assert details.providers[0].provider_id == "alpaca" and details.providers[0].tradable
    assert details.provenance_sources == ("nasdaq_listed",)
    assert details.warnings == ()
    assert "secret-asset-id" not in repr(details) and "payload-that-must-not-leak" not in repr(
        details
    )


async def test_details_warn_about_lifecycle_and_follow_redirects(factory: Factory) -> None:
    seed = await _seed(factory)
    async with factory() as session:
        old = await get_instrument_details(session, seed.oldco)
        redirected = await get_instrument_details(session, seed.gone)
        missing = await get_instrument_details(session, uuid.uuid4())
    assert old is not None and old.warnings == ("LIFECYCLE_DELISTED",)
    assert redirected is not None
    assert redirected.instrument_id == seed.aapl and redirected.redirected_from == seed.gone
    assert missing is None


@pytest.fixture
async def client(settings_factory, factory: Factory) -> AsyncIterator[httpx.AsyncClient]:  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def _db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as http:
        yield http


async def test_http_details_and_venues(client: httpx.AsyncClient, factory: Factory) -> None:
    seed = await _seed(factory)
    assert (await client.get(f"/api/v1/instruments/{seed.aapl}")).status_code == 401
    assert (await client.get("/api/v1/venues")).status_code == 401

    login = await client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200

    detail = await client.get(f"/api/v1/instruments/{seed.aapl}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["symbol"] == "AAPL" and body["venue"]["mic"] == "XNAS"
    assert body["providers"][0]["provider_id"] == "alpaca"
    assert "secret-asset-id" not in detail.text and "payload-that-must-not-leak" not in detail.text
    forbidden = {"last_price", "price", "day_change", "volume", "rsi", "macd", "prediction"}
    assert not forbidden & set(body)

    assert (await client.get(f"/api/v1/instruments/{uuid.uuid4()}")).status_code == 404
    assert (await client.get("/api/v1/instruments/not-a-uuid")).status_code == 422
    redirected = await client.get(f"/api/v1/instruments/{seed.gone}")
    assert redirected.json()["redirected_from"] == str(seed.gone)

    venues = (await client.get("/api/v1/venues")).json()["venues"]
    assert [v["mic"] for v in venues] == ["XNAS", "XNYS"]
    one = await client.get("/api/v1/venues/xnas")
    assert one.status_code == 200 and one.json()["country_code"] == "US"
    assert (await client.get("/api/v1/venues/ZZZZ")).status_code == 404
    assert (await client.get("/api/v1/venues/toolong")).status_code == 422
    # /instruments/search still routes to search, not to the {instrument_id} route
    assert (await client.get("/api/v1/instruments/search", params={"q": "AAPL"})).status_code == 200
    assert normalize_symbol_text("BRK.B") == "brkb"
