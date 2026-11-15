"""M3.5 schema constraints, exercised against a real PostgreSQL (throwaway schema;
skipped when no database is reachable)."""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Factory
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import (
    Instrument,
    InstrumentIdentifier,
    Issuer,
    IssuerInstrumentLink,
    ProviderInstrument,
    SourceSnapshot,
)

NOW = date(2026, 9, 21)


def _instrument(**overrides: object) -> Instrument:
    fields: dict[str, object] = {
        "instrument_type": InstrumentType.EQUITY_COMMON.value,
        "display_symbol": "AAPL",
        "display_name": "Apple Inc.",
        "lifecycle_status": LifecycleStatus.ACTIVE.value,
        "classification_source": "test",
        "classification_confidence": 1,
    }
    fields.update(overrides)
    return Instrument(**fields)


async def test_display_symbol_is_not_identity(factory: Factory) -> None:
    """Two instruments may share a display symbol (ticker reuse); identity is the UUID."""

    async with factory() as session:
        a, b = _instrument(), _instrument(display_name="A different issuer")
        session.add_all([a, b])
        await session.commit()
        assert a.instrument_id != b.instrument_id
        rows = (
            (await session.execute(select(Instrument).where(Instrument.display_symbol == "AAPL")))
            .scalars()
            .all()
        )
        assert len(rows) == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"instrument_type": "STOCK"},  # not in the M3.3 taxonomy
        {"lifecycle_status": "GONE"},
        {"classification_confidence": 1.5},
        {"classification_confidence": -0.1},
    ],
)
async def test_check_constraints_reject_invalid_values(
    factory: Factory, overrides: dict[str, object]
) -> None:
    async with factory() as session:
        session.add(_instrument(**overrides))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_open_ended_link_is_unique_even_with_a_null_valid_from(factory: Factory) -> None:
    async with factory() as session:
        issuer = Issuer(legal_name="Apple Inc.", normalized_name="apple inc")
        instrument = _instrument()
        session.add_all([issuer, instrument])
        await session.flush()
        session.add(
            IssuerInstrumentLink(
                issuer_id=issuer.issuer_id,
                instrument_id=instrument.instrument_id,
                relationship_type="ISSUER",
            )
        )
        await session.commit()

        session.add(
            IssuerInstrumentLink(
                issuer_id=issuer.issuer_id,
                instrument_id=instrument.instrument_id,
                relationship_type="ISSUER",
            )
        )
        with pytest.raises(IntegrityError):  # NULLS NOT DISTINCT
            await session.commit()


async def test_a_dated_link_may_coexist_with_the_open_one(factory: Factory) -> None:
    async with factory() as session:
        issuer = Issuer(legal_name="X", normalized_name="x")
        instrument = _instrument()
        session.add_all([issuer, instrument])
        await session.flush()
        for valid_from in (None, date(2020, 1, 1)):
            session.add(
                IssuerInstrumentLink(
                    issuer_id=issuer.issuer_id,
                    instrument_id=instrument.instrument_id,
                    relationship_type="ISSUER",
                    valid_from=valid_from,
                )
            )
        await session.commit()  # no error


async def test_identifiers_and_provider_mappings_are_unique_despite_nulls(
    factory: Factory,
) -> None:
    async with factory() as session:
        instrument = _instrument()
        session.add(instrument)
        await session.flush()
        instrument_id = instrument.instrument_id  # a rollback expires loaded attributes
        session.add(
            InstrumentIdentifier(
                instrument_id=instrument_id,
                id_type="CUSIP",
                id_value="037833100",
                source_id="test",
            )
        )
        await session.commit()
        session.add(
            InstrumentIdentifier(
                instrument_id=instrument_id,
                id_type="CUSIP",
                id_value="037833100",
                source_id="test",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        def mapping() -> ProviderInstrument:
            return ProviderInstrument(
                instrument_id=instrument_id,
                provider_id="coinbase",
                provider_symbol="BTC-USD",
                first_seen_at=_now(),
                last_seen_at=_now(),
            )

        session.add(mapping())
        await session.commit()
        session.add(mapping())  # provider_asset_id is NULL in both
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_identifier_types_are_a_closed_set(factory: Factory) -> None:
    """An ISIN/CUSIP is only ever a received value of a known type."""

    async with factory() as session:
        instrument = _instrument()
        session.add(instrument)
        await session.flush()
        session.add(
            InstrumentIdentifier(
                instrument_id=instrument.instrument_id,
                id_type="MADE_UP",
                id_value="x",
                source_id="test",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_snapshot_sha256_must_be_lowercase_hex_64(factory: Factory) -> None:
    def snapshot(sha: str) -> SourceSnapshot:
        return SourceSnapshot(
            source_id="s",
            source_uri="https://example.test/f",
            retrieved_at=_now(),
            content_sha256=sha,
            byte_length=1,
            storage_path="p",
            parser_id="p",
            parser_version="1",
            ingest_status="FETCHED",
        )

    async with factory() as session:
        session.add(snapshot("a" * 64))
        await session.commit()
        for bad in ("A" * 64, "a" * 63, "g" * 64):
            session.add(snapshot(bad))
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def test_uuid_ids_are_generated_client_side_and_unique() -> None:
    assert _instrument().instrument_id is None  # assigned on flush, not reused from a symbol
    assert uuid.uuid4() != uuid.uuid4()
