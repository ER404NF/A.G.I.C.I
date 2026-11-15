"""Nasdaq Trader symbol-directory parsers (M3.2.2, M3.2.3, M3.13).

``nasdaqlisted.txt``::

    Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares

``otherlisted.txt``::

    ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol

Both end with a ``File Creation Time: ...`` footer, which is extracted as
metadata and never treated as a security. ``ETF=N`` does NOT mean "common stock"
— these directories mix many security types — so nothing here classifies;
``classification.py`` does, from the explicit fields plus the name.

The stored source spellings are preserved verbatim (punctuation and suffix
differences included): a symbol is uppercased for *validation* only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from trading_platform.instruments.parsers.common import (
    ParseResult,
    ParseWarning,
    decode_text,
    parse_optional_int,
    parse_yn,
    read_pipe_table,
)

NASDAQ_LISTED_PARSER_ID = "nasdaq_listed_pipe"
NASDAQ_OTHERLISTED_PARSER_ID = "nasdaq_otherlisted_pipe"
PARSER_VERSION = "1"

NASDAQ_LISTED_HEADER = [
    "Symbol",
    "Security Name",
    "Market Category",
    "Test Issue",
    "Financial Status",
    "Round Lot Size",
    "ETF",
    "NextShares",
]
# Earlier files omitted the trailing NextShares column; accept that variant explicitly
# rather than loosening the header check.
NASDAQ_LISTED_HEADER_LEGACY = NASDAQ_LISTED_HEADER[:-1]

NASDAQ_OTHERLISTED_HEADER = [
    "ACT Symbol",
    "Security Name",
    "Exchange",
    "CQS Symbol",
    "ETF",
    "Round Lot Size",
    "Test Issue",
    "NASDAQ Symbol",
]

# Real listings use letters, digits and a few separators. A lowercase or
# otherwise odd symbol is treated as corruption (M3.7.3 "symbols ... lowercase/
# corrupted"), not silently uppercased.
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-$+^=/]{0,19}$")

_KNOWN_MARKET_CATEGORIES = {"Q", "G", "S"}


@dataclass(frozen=True)
class NasdaqListedRecord:
    symbol: str
    security_name: str
    market_category: str
    test_issue: bool
    financial_status: str
    round_lot_size: int | None
    etf: bool
    next_shares: bool | None


@dataclass(frozen=True)
class NasdaqOtherListedRecord:
    act_symbol: str
    security_name: str
    exchange_code: str
    cqs_symbol: str | None
    etf: bool
    round_lot_size: int | None
    test_issue: bool
    nasdaq_symbol: str | None


def parse_file_creation_time(footer: str | None) -> dict[str, str | None]:
    """``File Creation Time: 0910202623:00|||...`` -> raw text plus, when it has the
    documented ``MMDDYYYYHH:MM`` shape, an ISO local timestamp. No timezone is
    assumed (the source does not state one), so none is attached."""

    if footer is None:
        return {"file_creation_time_raw": None, "file_creation_time_local": None}
    raw = footer.split(":", 1)[1].split("|", 1)[0].strip()
    try:
        parsed = datetime.strptime(raw, "%m%d%Y%H:%M").isoformat()
    except ValueError:
        parsed = None
    return {"file_creation_time_raw": raw, "file_creation_time_local": parsed}


def _symbol_or_none(value: str) -> str | None:
    return value if value else None


def parse_nasdaq_listed(data: bytes) -> ParseResult[NasdaqListedRecord]:
    table = read_pipe_table(
        decode_text(data), accepted_headers=[NASDAQ_LISTED_HEADER, NASDAQ_LISTED_HEADER_LEGACY]
    )
    result: ParseResult[NasdaqListedRecord] = ParseResult(
        footer=parse_file_creation_time(table.footer)
    )
    for line, cells in table.rows:
        result.total_rows += 1
        # tolerate the legacy 7-column shape
        if len(cells) == 7:
            cells = [*cells, ""]
        if len(cells) != 8:
            _reject(result, line, "WRONG_COLUMN_COUNT", f"expected 8 columns, got {len(cells)}")
            continue
        symbol, name, category, test, status, lot, etf, shares = cells
        try:
            if not _SYMBOL_RE.match(symbol):
                raise ValueError(f"invalid symbol {symbol!r}")
            if not name:
                raise ValueError("blank security name")
            test_flag = parse_yn(test)
            etf_flag = parse_yn(etf)
            if test_flag is None or etf_flag is None:
                raise ValueError("Test Issue and ETF must be Y/N")
            record = NasdaqListedRecord(
                symbol=symbol,
                security_name=name,
                market_category=category,
                test_issue=test_flag,
                financial_status=status,
                round_lot_size=parse_optional_int(lot),
                etf=etf_flag,
                next_shares=parse_yn(shares),
            )
        except ValueError as exc:
            _reject(result, line, "INVALID_ROW", str(exc))
            continue
        if category not in _KNOWN_MARKET_CATEGORIES:
            result.warnings.append(
                ParseWarning("UNKNOWN_MARKET_CATEGORY", f"{symbol}: {category!r}", line)
            )
        result.records.append(record)
    return result


def parse_nasdaq_otherlisted(data: bytes) -> ParseResult[NasdaqOtherListedRecord]:
    table = read_pipe_table(decode_text(data), accepted_headers=[NASDAQ_OTHERLISTED_HEADER])
    result: ParseResult[NasdaqOtherListedRecord] = ParseResult(
        footer=parse_file_creation_time(table.footer)
    )
    for line, cells in table.rows:
        result.total_rows += 1
        if len(cells) != 8:
            _reject(result, line, "WRONG_COLUMN_COUNT", f"expected 8 columns, got {len(cells)}")
            continue
        act, name, exchange, cqs, etf, lot, test, nasdaq = cells
        try:
            if not _SYMBOL_RE.match(act):
                raise ValueError(f"invalid ACT symbol {act!r}")
            if not name:
                raise ValueError("blank security name")
            if not exchange:
                raise ValueError("blank exchange code")
            etf_flag = parse_yn(etf)
            test_flag = parse_yn(test)
            if etf_flag is None or test_flag is None:
                raise ValueError("ETF and Test Issue must be Y/N")
            record = NasdaqOtherListedRecord(
                act_symbol=act,
                security_name=name,
                exchange_code=exchange,
                cqs_symbol=_symbol_or_none(cqs),
                etf=etf_flag,
                round_lot_size=parse_optional_int(lot),
                test_issue=test_flag,
                nasdaq_symbol=_symbol_or_none(nasdaq),
            )
        except ValueError as exc:
            _reject(result, line, "INVALID_ROW", str(exc))
            continue
        result.records.append(record)
    return result


def _reject(result: ParseResult, line: int, code: str, message: str) -> None:  # type: ignore[type-arg]
    result.unparsable += 1
    result.warnings.append(ParseWarning(code, message, line))
