"""Pure parser tests over synthetic fixtures in the documented formats (M3.13)."""

from __future__ import annotations

from pathlib import Path

import pytest

from trading_platform.instruments.parsers.common import (
    NotADataFileError,
    SchemaMismatchError,
    decode_text,
)
from trading_platform.instruments.parsers.nasdaq_pipe import (
    parse_file_creation_time,
    parse_nasdaq_listed,
    parse_nasdaq_otherlisted,
)
from trading_platform.instruments.parsers.sec_json import (
    normalize_cik,
    parse_sec_company_tickers_exchange,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def test_nasdaq_listed_parses_valid_rows_and_rejects_bad_ones() -> None:
    result = parse_nasdaq_listed(_read("nasdaqlisted.txt"))
    symbols = [r.symbol for r in result.records]
    assert symbols == ["AAPL", "QQQ", "ZVZZT", "ABCDW"]
    assert result.total_rows == 6
    assert result.unparsable == 2  # lowercase symbol, bad Y/N flag
    assert result.unparsable_ratio == pytest.approx(2 / 6)
    by_symbol = {r.symbol: r for r in result.records}
    assert by_symbol["QQQ"].etf is True
    assert by_symbol["ZVZZT"].test_issue is True
    assert by_symbol["AAPL"].round_lot_size == 100


def test_footer_is_metadata_not_a_security() -> None:
    result = parse_nasdaq_listed(_read("nasdaqlisted.txt"))
    assert all(not r.symbol.startswith("File") for r in result.records)
    assert result.footer["file_creation_time_raw"] == "0910202623:00"
    assert result.footer["file_creation_time_local"] == "2026-09-10T23:00:00"


def test_file_creation_time_unparseable_keeps_raw_only() -> None:
    parsed = parse_file_creation_time("File Creation Time: garbage|||")
    assert parsed == {"file_creation_time_raw": "garbage", "file_creation_time_local": None}
    assert parse_file_creation_time(None)["file_creation_time_raw"] is None


def test_otherlisted_preserves_source_spelling() -> None:
    result = parse_nasdaq_otherlisted(_read("otherlisted.txt"))
    assert result.unparsable == 0
    brk = result.records[0]
    assert brk.act_symbol == "BRK.B"
    assert brk.nasdaq_symbol == "BRK/B"
    assert brk.exchange_code == "N"
    assert result.records[1].etf is True


def test_wrong_header_is_schema_mismatch() -> None:
    with pytest.raises(SchemaMismatchError):
        parse_nasdaq_listed(b"Ticker|Name\nAAPL|Apple\n")


def test_legacy_seven_column_header_accepted() -> None:
    data = (
        b"Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF\n"
        b"AAPL|Apple Inc. - Common Stock|Q|N|N|100|N\n"
    )
    result = parse_nasdaq_listed(data)
    assert result.records[0].next_shares is None


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"   \n",
        b"<!DOCTYPE html><html><body>Access denied</body></html>",
        b"<html><head></head></html>",
        b"\x00\x01\x02binary",
        b"\xff\xfe\xfa not utf8",
    ],
)
def test_non_data_bodies_are_rejected(body: bytes) -> None:
    with pytest.raises(NotADataFileError):
        decode_text(body)
    with pytest.raises(NotADataFileError):
        parse_nasdaq_listed(body)


def test_utf8_bom_tolerated() -> None:
    assert decode_text(b"\xef\xbb\xbfhello") == "hello"


def test_sec_parses_and_pads_cik() -> None:
    result = parse_sec_company_tickers_exchange(_read("sec_company_tickers_exchange.json"))
    assert [r.ticker for r in result.records] == ["AAPL", "BRK-B"]
    assert result.records[0].cik == "0000320193"
    assert result.unparsable == 1  # blank name


def test_sec_schema_mismatch_and_not_json() -> None:
    with pytest.raises(SchemaMismatchError):
        parse_sec_company_tickers_exchange(b'{"fields": ["a"], "data": []}')
    with pytest.raises(NotADataFileError):
        parse_sec_company_tickers_exchange(b"{not json")
    with pytest.raises(SchemaMismatchError):
        parse_sec_company_tickers_exchange(b"[1, 2]")


@pytest.mark.parametrize("bad", [0, -5, True, "abc", 10**10])
def test_normalize_cik_rejects_invalid(bad: object) -> None:
    with pytest.raises(ValueError):
        normalize_cik(bad)


def test_normalize_cik_accepts_string_number() -> None:
    assert normalize_cik(" 42 ") == "0000000042"
