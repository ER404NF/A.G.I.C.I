"""Parsers for the identity-only reference sources: Coinbase products, ECB FX reference
series, U.S. Treasury auctions (M3.2.11-M3.2.13, M3.8.4-M3.8.6).

All three yield the same neutral ``RefRecord`` (an instrument identity, never a price). They are
pure and treat their input as untrusted: HTML/empty bodies fail closed, a renamed schema is a
``SchemaMismatchError``, and a bad row is counted and skipped, never guessed.

The field names each parser expects follow the sources' public documentation as the project
understood it; nothing here has been checked against a live response
(``last_verified: not verified`` in ``config/instrument_master.yaml``).
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from trading_platform.instruments.parsers.common import (
    NotADataFileError,
    ParseResult,
    ParseWarning,
    SchemaMismatchError,
    decode_text,
)

COINBASE_PARSER_ID = "coinbase_public_products"
ECB_PARSER_ID = "ecb_fx_reference_series"
TREASURY_PARSER_ID = "treasury_auctions"
PARSER_VERSION = "1"

# InstrumentType values (kept as strings here: parsers never import the ORM enums)
CRYPTO_SPOT_PAIR = "CRYPTO_SPOT_PAIR"
FX_REFERENCE_PAIR = "FX_REFERENCE_PAIR"


@dataclass(frozen=True)
class RefRecord:
    symbol: str
    name: str
    instrument_type: str
    lifecycle: str = "ACTIVE"  # ACTIVE | INACTIVE | MATURED
    base_currency: str | None = None
    quote_currency: str | None = None
    maturity_date: date | None = None
    venue_name: str | None = None  # a provider venue without an ISO MIC (Coinbase)
    identifiers: tuple[tuple[str, str], ...] = ()  # (IdentifierType value, value)
    provider_id: str | None = None
    provider_status: str | None = None
    tradable: bool | None = None
    details: tuple[tuple[str, str], ...] = ()  # extra display facts, all strings


def _json(data: bytes) -> Any:
    text = decode_text(data)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise NotADataFileError(f"not valid JSON: {exc.msg}") from exc


# -- Coinbase ---------------------------------------------------------------------------------
_ASSET = re.compile(r"^[A-Z0-9]{1,20}$")


def parse_coinbase_products(data: bytes) -> ParseResult[RefRecord]:
    document = _json(data)
    products = document.get("products") if isinstance(document, dict) else None
    if not isinstance(products, list):
        raise SchemaMismatchError("Coinbase response has no 'products' list")

    result: ParseResult[RefRecord] = ParseResult()
    seen: set[str] = set()
    for index, product in enumerate(products):
        result.total_rows += 1
        try:
            if not isinstance(product, dict):
                raise ValueError("product is not an object")
            if str(product.get("product_type", "SPOT")).upper() != "SPOT":
                result.total_rows -= 1  # futures etc. are simply out of scope, not bad rows
                continue
            product_id = str(product.get("product_id", "")).strip().upper()
            base = str(product.get("base_currency_id", "")).strip().upper()
            quote = str(product.get("quote_currency_id", "")).strip().upper()
            if not (_ASSET.match(base) and _ASSET.match(quote)):
                raise ValueError(f"invalid base/quote for {product_id or '?'}")
            if product_id != f"{base}-{quote}":
                raise ValueError(f"product_id {product_id!r} does not match {base}-{quote}")
            if product_id in seen:
                raise ValueError(f"duplicate product {product_id}")
            seen.add(product_id)
            status = str(product.get("status", "")).strip().lower()
            disabled = bool(product.get("trading_disabled")) or bool(product.get("is_disabled"))
            online = status == "online" and not disabled
            base_name = str(product.get("base_name") or "").strip()
            result.records.append(
                RefRecord(
                    symbol=product_id,
                    name=f"{base_name or base} / {quote}",
                    instrument_type=CRYPTO_SPOT_PAIR,
                    lifecycle="ACTIVE" if online else "INACTIVE",
                    base_currency=base,
                    quote_currency=quote,
                    venue_name="Coinbase",
                    identifiers=(("COINBASE_PRODUCT_ID", product_id),),
                    provider_id="coinbase",
                    provider_status=status or None,
                    tradable=online,
                )
            )
        except ValueError as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"product {index}: {exc}", None))
    return result


# -- ECB --------------------------------------------------------------------------------------
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_ECB_REQUIRED = ("KEY", "FREQ", "CURRENCY", "CURRENCY_DENOM", "EXR_TYPE", "EXR_SUFFIX")


def parse_ecb_series(data: bytes) -> ParseResult[RefRecord]:
    text = decode_text(data)
    reader = csv.reader(io.StringIO(text))
    try:
        header = [cell.strip().upper() for cell in next(reader)]
    except StopIteration as exc:
        raise SchemaMismatchError("no header row") from exc
    missing = [name for name in _ECB_REQUIRED if name not in header]
    if missing:
        raise SchemaMismatchError(f"ECB header is missing columns: {', '.join(missing)}")
    index = {name: position for position, name in enumerate(header)}

    def cell(row: list[str], name: str) -> str:
        position = index[name]
        return row[position].strip().upper() if position < len(row) else ""

    result: ParseResult[RefRecord] = ParseResult()
    seen: set[str] = set()
    for line, row in enumerate(reader, start=2):
        if not any(part.strip() for part in row):
            continue
        result.total_rows += 1
        try:
            currency = cell(row, "CURRENCY")
            denominator = cell(row, "CURRENCY_DENOM")
            if not _CURRENCY.match(currency) or not _CURRENCY.match(denominator):
                raise ValueError(f"invalid currency codes {currency!r}/{denominator!r}")
            # only the euro foreign-exchange reference series (EXR, spot, average): no cross-rate
            # explosion (M3.8.5)
            if (
                denominator != "EUR"
                or cell(row, "EXR_TYPE") != "SP00"
                or cell(row, "EXR_SUFFIX") != "A"
                or cell(row, "FREQ") != "D"
            ):
                result.total_rows -= 1
                continue
            if currency == "EUR" or currency in seen:
                if currency in seen:
                    result.total_rows -= 1  # the same pair via another series: not a new row
                    continue
                raise ValueError("EUR against itself")
            seen.add(currency)
            result.records.append(
                RefRecord(
                    symbol=f"EUR/{currency}",
                    name=f"Euro / {currency} (ECB reference rate)",
                    instrument_type=FX_REFERENCE_PAIR,
                    base_currency="EUR",
                    quote_currency=currency,
                    provider_id="ecb",
                    provider_status="published",
                    tradable=False,  # reference rates are for information, not executable
                    details=(("series_key", cell(row, "KEY")),),
                )
            )
        except ValueError as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"line {line}: {exc}", line))
    return result


# -- Treasury ---------------------------------------------------------------------------------
_CUSIP = re.compile(r"^[A-Z0-9]{9}$")
_TREASURY_TYPES = {"BILL": "TREASURY_BILL", "CMB": "TREASURY_BILL", "NOTE": "TREASURY_NOTE"}
_TREASURY_TYPES |= {"BOND": "TREASURY_BOND", "FRN": "TREASURY_FRN", "TIPS": "TREASURY_TIPS"}


def _date(value: Any) -> date | None:
    if value in (None, "", "null"):
        return None
    return date.fromisoformat(str(value)[:10])


def _yes(value: Any) -> bool:
    return str(value or "").strip().lower() in {"yes", "true", "y"}


def parse_treasury_auctions(data: bytes) -> ParseResult[RefRecord]:
    document = _json(data)
    rows = document.get("data") if isinstance(document, dict) else None
    if not isinstance(rows, list):
        raise SchemaMismatchError("Treasury response has no 'data' list")

    result: ParseResult[RefRecord] = ParseResult()
    by_cusip: dict[str, tuple[date | None, RefRecord]] = {}
    for index, row in enumerate(rows):
        result.total_rows += 1
        try:
            if not isinstance(row, dict):
                raise ValueError("row is not an object")
            cusip = str(row.get("cusip", "")).strip().upper()
            if not _CUSIP.match(cusip):
                raise ValueError(f"invalid CUSIP {cusip!r}")
            kind = str(row.get("security_type", "")).strip().upper()
            instrument_type = _TREASURY_TYPES.get(kind)
            if instrument_type is None:
                raise ValueError(f"unknown security type {kind!r}")
            # the security's own nature wins over the auction-format label
            if _yes(row.get("inflation_index_security")):
                instrument_type = "TREASURY_TIPS"
            elif _yes(row.get("floating_rate")):
                instrument_type = "TREASURY_FRN"
            maturity = _date(row.get("maturity_date"))
            auction = _date(row.get("auction_date"))
            term = str(row.get("security_term", "")).strip()
            label = instrument_type.removeprefix("TREASURY_").title()
            name = "U.S. Treasury TIPS" if label == "Tips" else f"U.S. Treasury {label}"
            if term:
                name += f" {term}"
            if maturity:
                name += f", matures {maturity.isoformat()}"
            record = RefRecord(
                symbol=cusip,
                name=name,
                instrument_type=instrument_type,
                maturity_date=maturity,  # MATURED is decided at reconciliation (observed date)
                identifiers=(("CUSIP", cusip),),
                details=(("security_term", term),) if term else (),
            )
        except ValueError as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"row {index}: {exc}", None))
            continue
        # Reopenings reuse a CUSIP: auctions are events, never new instruments (M3.8.6).
        previous = by_cusip.get(cusip)
        if previous is None or (auction or date.min) >= (previous[0] or date.min):
            by_cusip[cusip] = (auction, record)
    result.records.extend(record for _, record in by_cusip.values())
    return result
