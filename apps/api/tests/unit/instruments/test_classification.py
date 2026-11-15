"""Deterministic classification rules (M3.6)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from trading_platform.instruments.classification import (
    CLASSIFICATION_CONFLICT,
    DEBT_CANDIDATE,
    EXPLICIT,
    NAME_RULE,
    classify_us_listing,
)
from trading_platform.instruments.enums import InstrumentType


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Apple Inc. - Common Stock", InstrumentType.EQUITY_COMMON),
        ("Example Corp - Warrant", InstrumentType.WARRANT),
        ("Example Corp - Common Stock and Warrants", InstrumentType.WARRANT),
        ("Example Acquisition Corp Rights", InstrumentType.RIGHT),
        ("Example Acquisition Corp Unit", InstrumentType.UNIT),
        ("Example Corp 6.5% Cumulative Preferred Stock", InstrumentType.EQUITY_PREFERRED),
        ("Foo Holdings American Depositary Shares", InstrumentType.ADR),
    ],
)
def test_name_rules(name: str, expected: InstrumentType) -> None:
    result = classify_us_listing(name, etf_flag=False)
    assert result.instrument_type is expected
    assert result.source == NAME_RULE
    assert result.confidence > 0


def test_adr_is_lower_confidence_than_strong_rules() -> None:
    adr = classify_us_listing("Foo American Depositary Shares", etf_flag=False)
    assert adr.confidence == Decimal("0.70")


def test_explicit_etf_flag_wins_with_full_confidence() -> None:
    result = classify_us_listing("SPDR S&P 500 ETF Trust", etf_flag=True)
    assert result.instrument_type is InstrumentType.ETF
    assert result.source == EXPLICIT
    assert result.confidence == Decimal("1.00")
    assert result.warnings == ()


def test_etf_flag_conflicting_with_name_emits_warning_but_keeps_explicit() -> None:
    result = classify_us_listing("Weird Fund Common Stock", etf_flag=True)
    assert result.instrument_type is InstrumentType.ETF
    assert CLASSIFICATION_CONFLICT in result.warnings


def test_unmatched_name_is_unknown_not_common_stock() -> None:
    result = classify_us_listing("Mystery Vehicle", etf_flag=False)
    assert result.instrument_type is InstrumentType.UNKNOWN
    assert result.confidence == Decimal("0.00")


@pytest.mark.parametrize(
    "name", ["Big Bank 5.25% Senior Notes due 2030", "Corp Debentures", "Foo ETN due 2028"]
)
def test_debt_like_names_are_flagged_not_guessed(name: str) -> None:
    result = classify_us_listing(name, etf_flag=False)
    assert result.instrument_type is InstrumentType.UNKNOWN
    assert DEBT_CANDIDATE in result.warnings
