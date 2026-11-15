"""Identity-only reference sources -> neutral staging records (M3.2.11-M3.2.13).

Coinbase products, ECB reference series and Treasury auctions all stage the same
``RefRecord`` shape; ``reference_reconcile`` turns it into instruments. Pure functions: no
database, no network.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from trading_platform.instruments.parsers.common import ParseResult
from trading_platform.instruments.parsers.reference import (
    COINBASE_PARSER_ID,
    ECB_PARSER_ID,
    PARSER_VERSION,
    TREASURY_PARSER_ID,
    RefRecord,
    parse_coinbase_products,
    parse_ecb_series,
    parse_treasury_auctions,
)
from trading_platform.instruments.sources.base import RawSnapshot, SourceInstrumentRecord

COINBASE_SOURCE_ID = "coinbase_public_products"
ECB_SOURCE_ID = "ecb_fx_reference_series"
TREASURY_SOURCE_ID = "treasury_auctions"

REFERENCE_PARSERS: Mapping[str, tuple[str, Callable[[bytes], ParseResult[RefRecord]]]] = {
    COINBASE_SOURCE_ID: (COINBASE_PARSER_ID, parse_coinbase_products),
    ECB_SOURCE_ID: (ECB_PARSER_ID, parse_ecb_series),
    TREASURY_SOURCE_ID: (TREASURY_PARSER_ID, parse_treasury_auctions),
}
REFERENCE_PARSER_VERSIONS: Mapping[str, str] = {sid: PARSER_VERSION for sid in REFERENCE_PARSERS}


def _raw(record: RefRecord) -> dict[str, Any]:
    return {
        "symbol": record.symbol,
        "name": record.name,
        "instrument_type": record.instrument_type,
        "lifecycle": record.lifecycle,
        "base_currency": record.base_currency,
        "quote_currency": record.quote_currency,
        "maturity_date": record.maturity_date.isoformat() if record.maturity_date else None,
        "venue_name": record.venue_name,
        "identifiers": [list(pair) for pair in record.identifiers],
        "provider_id": record.provider_id,
        "provider_status": record.provider_status,
        "tradable": record.tradable,
        "details": dict(record.details),
    }


def stage_reference(source_id: str, snapshot: RawSnapshot) -> list[SourceInstrumentRecord]:
    _, parse = REFERENCE_PARSERS[source_id]
    return [
        SourceInstrumentRecord(
            source_id=source_id,
            source_key=record.symbol,
            raw_record=_raw(record),
            parsed_symbol=record.symbol,
            parsed_name=record.name,
            parsed_type=record.instrument_type,
            parsed_exchange=record.venue_name,
            parsed_status=record.lifecycle,
        )
        for record in parse(snapshot.content).records
    ]
