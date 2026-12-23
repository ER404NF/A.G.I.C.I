"""The currency pairs the platform offers (ADR-0102).

A short, fixed list of major pairs with stable ids, added once. It is not a claim about what any
broker trades. The pairs are searchable like any instrument.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import AliasType, InstrumentType, LifecycleStatus
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentSearchAlias,
    InstrumentSearchDocument,
)
from trading_platform.instruments.search import normalize_name_text, normalize_symbol_text

SOURCE_ID = "platform_fx_pairs"
_NAMESPACE = uuid.UUID("6f1a6c52-8d0e-4d3b-9a57-0b7f5c2a4e11")
CURRENCY_NAMES = {
    "AUD": "Australian dollar",
    "CAD": "Canadian dollar",
    "CHF": "Swiss franc",
    "EUR": "Euro",
    "GBP": "British pound",
    "JPY": "Japanese yen",
    "NZD": "New Zealand dollar",
    "USD": "US dollar",
}
# Market convention decides which currency comes first (there is no USD/EUR, only EUR/USD).
PAIRS = (
    "EUR/USD",
    "USD/JPY",
    "GBP/USD",
    "AUD/USD",
    "USD/CHF",
    "USD/CAD",
    "NZD/USD",
    "EUR/GBP",
    "EUR/JPY",
    "GBP/JPY",
)


def pair_id(symbol: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, symbol)


async def ensure_fx_pairs(session: AsyncSession, *, now: datetime) -> int:
    """Add the pairs that are missing, in the caller's transaction. Returns how many."""

    wanted = {pair_id(symbol): symbol for symbol in PAIRS}
    existing = set(
        (
            await session.scalars(
                select(Instrument.instrument_id).where(Instrument.instrument_id.in_(wanted))
            )
        ).all()
    )
    missing = {key: symbol for key, symbol in wanted.items() if key not in existing}
    for instrument_id, symbol in missing.items():
        base, quote = symbol.split("/")
        name = f"{CURRENCY_NAMES[base]} / {CURRENCY_NAMES[quote]}"
        session.add(
            Instrument(
                instrument_id=instrument_id,
                instrument_type=InstrumentType.FX_SPOT_PAIR.value,
                display_symbol=symbol,
                display_name=name,
                currency=quote,
                base_currency=base,
                quote_currency=quote,
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source=SOURCE_ID,
                classification_confidence=Decimal(1),
            )
        )
    await session.flush()
    for instrument_id, symbol in missing.items():
        base, quote = symbol.split("/")
        name = f"{CURRENCY_NAMES[base]} / {CURRENCY_NAMES[quote]}"
        session.add(
            InstrumentAlias(
                instrument_id=instrument_id,
                alias_type=AliasType.LISTING_SYMBOL.value,
                alias_value=symbol,
                normalized_alias=normalize_symbol_text(symbol),
                source_id=SOURCE_ID,
                is_primary=True,
            )
        )
        session.add(
            InstrumentSearchDocument(
                instrument_id=instrument_id,
                primary_symbol=symbol,
                normalized_symbol=normalize_symbol_text(symbol),
                display_name=name,
                normalized_name=normalize_name_text(name),
                instrument_type=InstrumentType.FX_SPOT_PAIR.value,
                market_mic=None,
                country_code=None,
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                provider_count=0,
                test_instrument=False,
                updated_at=now,
            )
        )
        session.add(
            InstrumentSearchAlias(
                instrument_id=instrument_id,
                normalized_alias=normalize_symbol_text(symbol),
                alias_type=AliasType.LISTING_SYMBOL.value,
            )
        )
    await session.flush()
    return len(missing)
