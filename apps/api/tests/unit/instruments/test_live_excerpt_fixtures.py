"""
The parsers against REAL responses captured on 2026-11-03 (CLOSEOUT 03-03).

Every other instrument-master fixture is synthetic, written from the project's reading of each
source's documentation. These files are small excerpts of what the live sources actually returned,
so a header or field name that the code spelled from memory is checked against the source itself.
Nasdaq Trader and ISO 10383 content is limited to the header and footer lines (their notes say to
verify the terms before redistributing rows); Coinbase (six products), ECB (the whole 1.8 KB file)
and Treasury (fifteen auction rows) are real response content. Refresh with the opt-in live tests
(`RUN_LIVE_SOURCE_TESTS=1`) and `instrument-master source-check`, never by editing these files by
hand.
"""

from __future__ import annotations

import json
from pathlib import Path

from trading_platform.instruments.parsers.iso_mic import parse_iso_mic
from trading_platform.instruments.parsers.nasdaq_pipe import (
    NASDAQ_LISTED_HEADER,
    NASDAQ_OTHERLISTED_HEADER,
    parse_nasdaq_listed,
    parse_nasdaq_otherlisted,
)
from trading_platform.instruments.parsers.reference import (
    parse_coinbase_products,
    parse_ecb_series,
    parse_treasury_auctions,
)

LIVE = Path(__file__).resolve().parents[2] / "fixtures" / "data" / "instrument_master"


def _bytes(name: str) -> bytes:
    return (LIVE / name).read_bytes()


def test_the_nasdaq_listed_header_is_exactly_what_nasdaq_publishes() -> None:
    header = _bytes("nasdaqlisted_header_and_footer_live.txt").decode().splitlines()[0]
    assert (
        header.split("|") == NASDAQ_LISTED_HEADER
    )  # the current 8-column layout, NextShares included
    result = parse_nasdaq_listed(_bytes("nasdaqlisted_header_and_footer_live.txt"))
    assert result.records == [] and result.warnings == []
    assert result.footer["file_creation_time_local"] == "2026-11-02T21:31:00"


def test_the_other_listed_header_is_exactly_what_nasdaq_publishes() -> None:
    header = _bytes("otherlisted_header_and_footer_live.txt").decode().splitlines()[0]
    assert header.split("|") == NASDAQ_OTHERLISTED_HEADER
    result = parse_nasdaq_otherlisted(_bytes("otherlisted_header_and_footer_live.txt"))
    assert result.records == [] and result.warnings == []
    # the live footer has one pipe fewer than the listed file's: both must be read
    assert result.footer["file_creation_time_local"] == "2026-11-02T21:31:00"


def test_the_iso_mic_header_is_accepted_and_names_the_columns_the_parser_needs() -> None:
    result = parse_iso_mic(_bytes("iso_mic_header_live.csv"))
    assert result.records == [] and result.warnings == []
    header = _bytes("iso_mic_header_live.csv").decode().strip()
    for column in ('"MIC"', '"OPERATING MIC"', '"MARKET NAME-INSTITUTION DESCRIPTION"', '"STATUS"'):
        assert column in header


def test_real_coinbase_products_parse_with_nothing_unparsable() -> None:
    result = parse_coinbase_products(_bytes("coinbase_products_live_excerpt.json"))
    assert len(result.records) == 6
    assert result.warnings == [] and not result.unparsable
    document = json.loads(_bytes("coinbase_products_live_excerpt.json"))
    assert {"product_id", "base_currency_id", "quote_currency_id", "status"} <= set(
        document["products"][0]
    )


def test_the_real_ecb_series_file_parses_completely() -> None:
    raw = _bytes("ecb_series_live.csv")
    assert raw.decode().splitlines()[0] == "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX"
    result = parse_ecb_series(raw)
    assert len(result.records) == 44
    assert result.warnings == [] and not result.unparsable


def test_real_treasury_auction_rows_parse_with_the_fields_the_url_asks_for() -> None:
    document = json.loads(_bytes("treasury_auctions_live_excerpt.json"))
    assert set(document["data"][0]) == {
        "auction_date",
        "cusip",
        "security_type",
        "security_term",
        "issue_date",
        "maturity_date",
        "reopening",
        "inflation_index_security",
        "floating_rate",
    }
    result = parse_treasury_auctions(_bytes("treasury_auctions_live_excerpt.json"))
    assert len(result.records) == 15
    assert result.warnings == [] and not result.unparsable
