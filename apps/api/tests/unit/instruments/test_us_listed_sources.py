"""Staging adapters: parsed rows -> neutral source records (M3.16)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from trading_platform.instruments.sources.base import RawSnapshot
from trading_platform.instruments.sources.us_listed import (
    NASDAQ_LISTED_SOURCE_ID,
    NASDAQ_OTHER_LISTED_SOURCE_ID,
    SEC_SOURCE_ID,
    TEST_ISSUE,
    UNMAPPED_EXCHANGE,
    stage_nasdaq_listed,
    stage_nasdaq_other_listed,
    stage_sec_company_tickers,
    validate_snapshot,
)

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 9, 21, tzinfo=UTC)


def _snap(source_id: str, name: str, content: bytes | None = None) -> RawSnapshot:
    data = (FIXTURES / name).read_bytes() if content is None else content
    return RawSnapshot(source_id, "https://example.invalid/" + name, data, NOW, name)


def test_nasdaq_listed_staging_classifies_and_flags_test_issues() -> None:
    records = {
        r.source_key: r
        for r in stage_nasdaq_listed(_snap(NASDAQ_LISTED_SOURCE_ID, "nasdaqlisted.txt"))
    }
    assert set(records) == {"AAPL", "QQQ", "ZVZZT", "ABCDW"}
    assert records["AAPL"].parsed_type == "EQUITY_COMMON"
    assert records["QQQ"].parsed_type == "ETF"
    assert records["ABCDW"].parsed_type == "WARRANT"
    assert records["AAPL"].parsed_exchange == "XNAS"
    assert TEST_ISSUE in records["ZVZZT"].parser_warnings
    assert records["ZVZZT"].parsed_status == "TEST"
    assert records["AAPL"].raw_record["security_name"] == "Apple Inc. - Common Stock"


def test_other_listed_maps_exchange_codes_to_mics() -> None:
    records = {
        r.source_key: r
        for r in stage_nasdaq_other_listed(_snap(NASDAQ_OTHER_LISTED_SOURCE_ID, "otherlisted.txt"))
    }
    assert records["BRK.B"].parsed_exchange == "XNYS"
    assert records["SPY"].parsed_exchange == "ARCX"
    assert records["SPY"].parsed_type == "ETF"
    assert records["BRK.B"].raw_record["nasdaq_symbol"] == "BRK/B"


def test_unmapped_exchange_code_is_warned_not_guessed() -> None:
    records = stage_nasdaq_other_listed(
        _snap(NASDAQ_OTHER_LISTED_SOURCE_ID, "otherlisted.txt"), {"N": "XNYS"}
    )
    spy = next(r for r in records if r.source_key == "SPY")
    assert spy.parsed_exchange is None
    assert UNMAPPED_EXCHANGE in spy.parser_warnings


def test_sec_staging_keys_by_cik_and_ticker_and_does_not_classify() -> None:
    records = stage_sec_company_tickers(_snap(SEC_SOURCE_ID, "sec_company_tickers_exchange.json"))
    assert [r.source_key for r in records] == ["0000320193:AAPL", "0001067983:BRK-B"]
    assert all(r.parsed_type is None for r in records)


def test_validate_snapshot_reports_reason_for_html_challenge() -> None:
    html = b"<!DOCTYPE html><html><body>Please verify you are human</body></html>"
    result = validate_snapshot(NASDAQ_LISTED_SOURCE_ID, _snap(NASDAQ_LISTED_SOURCE_ID, "x", html))
    assert not result.ok
    assert "HTML" in result.reasons[0]


def test_validate_snapshot_ok_and_unknown_source() -> None:
    assert validate_snapshot(
        NASDAQ_LISTED_SOURCE_ID, _snap(NASDAQ_LISTED_SOURCE_ID, "nasdaqlisted.txt")
    ).ok
    assert not validate_snapshot("nope", _snap("nope", "nasdaqlisted.txt")).ok
