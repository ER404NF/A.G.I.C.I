"""SEC ``company_tickers_exchange.json`` parser (M3.2.5, M3.13).

Shape::

    {"fields": ["cik", "name", "ticker", "exchange"],
     "data": [[320193, "Apple Inc.", "AAPL", "Nasdaq"], ...]}

The CIK identifies the *issuer/filer*, not one security, so it is attached to an
issuer downstream and never becomes an instrument key. It is normalized to a
10-digit string (``f"{int(cik):010d}"``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from trading_platform.instruments.parsers.common import (
    NotADataFileError,
    ParseResult,
    ParseWarning,
    SchemaMismatchError,
    decode_text,
)

SEC_PARSER_ID = "sec_company_tickers_exchange"
PARSER_VERSION = "1"
EXPECTED_FIELDS = ["cik", "name", "ticker", "exchange"]


@dataclass(frozen=True)
class SecTickerRecord:
    cik: str  # 10 digits, zero padded
    name: str
    ticker: str
    exchange: str | None


def normalize_cik(value: Any) -> str:
    if isinstance(value, bool):
        raise ValueError("CIK must be an integer, not a boolean")
    if isinstance(value, str):
        value = value.strip()
    number = int(value)
    if number <= 0 or number > 9_999_999_999:
        raise ValueError(f"CIK out of range: {value!r}")
    return f"{number:010d}"


def parse_sec_company_tickers_exchange(data: bytes) -> ParseResult[SecTickerRecord]:
    text = decode_text(data)
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise NotADataFileError(f"not valid JSON: {exc.msg}") from exc
    if not isinstance(document, dict) or document.get("fields") != EXPECTED_FIELDS:
        raise SchemaMismatchError(
            f"unexpected SEC schema; expected fields {EXPECTED_FIELDS!r}, "
            f"got {document.get('fields') if isinstance(document, dict) else type(document)!r}"
        )
    rows = document.get("data")
    if not isinstance(rows, list):
        raise SchemaMismatchError("SEC document has no 'data' list")

    result: ParseResult[SecTickerRecord] = ParseResult()
    for index, row in enumerate(rows):
        result.total_rows += 1
        try:
            if not isinstance(row, list) or len(row) != 4:
                raise ValueError("row is not a 4-element list")
            cik, name, ticker, exchange = row
            if not isinstance(name, str) or not name.strip():
                raise ValueError("blank name")
            if not isinstance(ticker, str) or not ticker.strip():
                raise ValueError("blank ticker")
            if exchange is not None and not isinstance(exchange, str):
                raise ValueError("exchange must be a string or null")
            result.records.append(
                SecTickerRecord(
                    cik=normalize_cik(cik),
                    name=name.strip(),
                    ticker=ticker.strip(),
                    exchange=exchange.strip() if exchange else None,
                )
            )
        except (ValueError, TypeError) as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"row {index}: {exc}", None))
    return result
