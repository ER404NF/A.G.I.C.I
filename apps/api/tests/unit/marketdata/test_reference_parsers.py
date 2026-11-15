"""ECB and Treasury reference-observation parsing (M4.30, M4.31, M4.107)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from trading_platform.instruments.parsers.common import NotADataFileError, SchemaMismatchError
from trading_platform.marketdata.reference import (
    parse_ecb_observations,
    parse_treasury_par_yields,
)

ECB_HEADER = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE"


def _ecb(*rows: str) -> bytes:
    return ("\n".join([ECB_HEADER, *rows]) + "\n").encode()


def test_ecb_rates_become_dated_reference_records_with_exact_decimals() -> None:
    result = parse_ecb_observations(
        _ecb(
            "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-09-18,1.1734",
            "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-09-21,1.17410",
            "EXR.D.JPY.EUR.SP00.A,D,JPY,EUR,SP00,A,2026-09-21,172.31",
        )
    )
    assert [(r.series_key, r.observation_date, r.value) for r in result.records] == [
        ("EUR_USD", date(2026, 9, 18), Decimal("1.1734")),
        ("EUR_USD", date(2026, 9, 21), Decimal("1.17410")),
        ("EUR_JPY", date(2026, 9, 21), Decimal("172.31")),
    ]
    first = result.records[0]
    assert (first.provider_id, first.frequency, first.unit) == (
        "ecb",
        "DAILY_WORKING_DAY",
        "USD per EUR",
    )
    assert result.unparsable == 0


def test_ecb_non_publication_days_are_absent_not_zero_and_other_series_are_ignored() -> None:
    result = parse_ecb_observations(
        _ecb(
            "k,D,USD,EUR,SP00,A,2026-09-19,",  # empty value: no rate published
            "k,D,USD,GBP,SP00,A,2026-09-19,0.86",  # not euro-based
            "k,D,USD,EUR,SP00,E,2026-09-19,1.17",  # end-of-period suffix
            "k,D,USD,EUR,SP00,A,2026-09-21,1.17",
        )
    )
    assert [r.observation_date for r in result.records] == [date(2026, 9, 21)]
    assert result.total_rows == 1 and result.unparsable == 0


def test_ecb_bad_rows_and_schema() -> None:
    with pytest.raises(SchemaMismatchError, match="OBS_VALUE"):
        parse_ecb_observations(b"KEY,CURRENCY\nx,USD\n")
    result = parse_ecb_observations(
        _ecb(
            "k,D,USD,EUR,SP00,A,not-a-date,1.1",
            "k,D,USD,EUR,SP00,A,2026-09-21,-3",
            "k,D,USD,EUR,SP00,A,2026-09-21,abc",
            "k,D,EUR,EUR,SP00,A,2026-09-21,1",
        )
    )
    assert result.records == [] and result.unparsable == 4
    with pytest.raises(NotADataFileError):
        parse_ecb_observations(b"<html>blocked</html>")


TREASURY = (
    "Date,1 Mo,2 Mo,3 Mo,6 Mo,1 Yr,2 Yr,10 Yr,30 Yr\n"
    "09/19/2026,4.31,4.30,4.25,4.05,3.85,3.60,4.10,4.70\n"
    "09/21/2026,4.30,,4.24,4.04,3.84,3.59,4.09,\n"
)


def test_treasury_par_yields_are_reference_series_per_tenor() -> None:
    result = parse_treasury_par_yields(TREASURY.encode())
    keys = {(r.series_key, r.observation_date): r.value for r in result.records}
    assert keys[("UST_PAR_10Y", date(2026, 9, 19))] == Decimal("4.10")
    assert keys[("UST_PAR_1M", date(2026, 9, 21))] == Decimal("4.30")
    record = result.records[0]
    assert (record.provider_id, record.frequency, record.unit) == (
        "us_treasury",
        "DAILY",
        "percent",
    )
    assert record.display_name.startswith("U.S. Treasury par yield")


def test_treasury_blank_cells_are_skipped_never_zero() -> None:
    result = parse_treasury_par_yields(TREASURY.encode())
    published = {(r.series_key, r.observation_date) for r in result.records}
    assert ("UST_PAR_2M", date(2026, 9, 21)) not in published
    assert ("UST_PAR_30Y", date(2026, 9, 21)) not in published
    assert all(r.value != 0 for r in result.records)
    assert len(result.records) == 8 + 6


def test_treasury_negative_yields_are_valid_but_absurd_ones_are_rejected() -> None:
    result = parse_treasury_par_yields(
        b"Date,1 Mo,10 Yr\n09/21/2026,-0.05,4.1\n09/22/2026,400,4.1\nbad,1,1\n"
    )
    assert {(r.series_key, r.value) for r in result.records} == {
        ("UST_PAR_1M", Decimal("-0.05")),
        ("UST_PAR_10Y", Decimal("4.1")),
    }
    assert result.unparsable == 2


def test_treasury_schema_mismatch() -> None:
    with pytest.raises(SchemaMismatchError, match="Date"):
        parse_treasury_par_yields(b"Day,1 Mo\n1,2\n")
    with pytest.raises(SchemaMismatchError, match="tenor"):
        parse_treasury_par_yields(b"Date,Foo\n09/21/2026,1\n")
