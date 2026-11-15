"""More corporate-action parser cases, added after the break-check showed what the first set did
not pin (CLOSEOUT 04-06; ADR-0085). Synthetic bodies written from the documented field lists."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from trading_platform.marketdata.corporate_actions import (
    RESPONSE_KEYS,
    CorporateActionType,
    parse_alpaca_corporate_actions,
    parse_item,
)

MINIMAL: dict[str, dict[str, Any]] = {
    "capital_gains_distributions": {
        "id": "k",
        "symbol": "S",
        "cusip": "c",
        "process_date": "2021-01-04",
        "ex_date": "2021-01-05",
    },
    "cash_dividends": {
        "id": "k",
        "symbol": "S",
        "cusip": "c",
        "rate": 1,
        "process_date": "2021-01-04",
        "ex_date": "2021-01-05",
    },
    "cash_mergers": {
        "id": "k",
        "acquiree_symbol": "S",
        "acquiree_cusip": "c",
        "rate": 1,
        "process_date": "2021-01-04",
        "effective_date": "2021-01-06",
    },
    "forward_splits": {
        "id": "k",
        "symbol": "S",
        "cusip": "c",
        "new_rate": 2,
        "old_rate": 1,
        "process_date": "2021-01-04",
        "ex_date": "2021-01-05",
    },
    "name_changes": {
        "id": "k",
        "old_symbol": "S",
        "old_cusip": "c",
        "new_symbol": "T",
        "new_cusip": "d",
        "process_date": "2021-01-04",
    },
    "partial_calls": {"id": "k", "symbol": "S", "process_date": "2021-01-04"},
    "redemptions": {
        "id": "k",
        "symbol": "S",
        "cusip": "c",
        "rate": 1,
        "process_date": "2021-01-04",
    },
    "reorganizations": {
        "id": "k",
        "symbol": "S",
        "cusip": "c",
        "process_date": "2021-01-04",
        "effective_date": "2021-01-06",
    },
    "reverse_splits": {
        "id": "k",
        "symbol": "S",
        "old_cusip": "c",
        "new_cusip": "d",
        "new_rate": 1,
        "old_rate": 2,
        "process_date": "2021-01-04",
        "ex_date": "2021-01-05",
    },
    "rights_distributions": {
        "id": "k",
        "source_symbol": "S",
        "source_cusip": "c",
        "new_symbol": "T",
        "new_cusip": "d",
        "rate": 1,
        "process_date": "2021-01-04",
        "ex_date": "2021-01-05",
        "payable_date": "2021-01-09",
    },
    "spin_offs": {
        "id": "k",
        "source_symbol": "S",
        "source_cusip": "c",
        "source_rate": 1,
        "new_symbol": "T",
        "new_cusip": "d",
        "new_rate": 1,
        "process_date": "2021-01-04",
        "ex_date": "2021-01-05",
    },
    "stock_and_cash_mergers": {
        "id": "k",
        "acquirer_symbol": "A",
        "acquirer_cusip": "a",
        "acquirer_rate": 1,
        "acquiree_symbol": "S",
        "acquiree_cusip": "c",
        "acquiree_rate": 1,
        "cash_rate": 2.5,
        "process_date": "2021-01-04",
        "effective_date": "2021-01-06",
    },
    "stock_dividends": {
        "id": "k",
        "symbol": "S",
        "cusip": "c",
        "rate": 0.05,
        "process_date": "2021-01-04",
        "ex_date": "2021-01-05",
    },
    "stock_mergers": {
        "id": "k",
        "acquirer_symbol": "A",
        "acquirer_cusip": "a",
        "acquirer_rate": 1,
        "acquiree_symbol": "S",
        "acquiree_cusip": "c",
        "acquiree_rate": 1,
        "process_date": "2021-01-04",
        "effective_date": "2021-01-06",
    },
    "unit_splits": {
        "id": "k",
        "old_symbol": "S",
        "old_cusip": "c",
        "old_rate": 1,
        "new_symbol": "T",
        "new_cusip": "d",
        "new_rate": 1,
        "alternate_symbol": "W",
        "alternate_cusip": "e",
        "alternate_rate": 1,
        "process_date": "2021-01-04",
        "effective_date": "2021-01-06",
    },
    "worthless_removals": {"id": "k", "symbol": "S", "cusip": "c", "process_date": "2021-01-04"},
}


def body(**groups: list[dict[str, Any]]) -> bytes:
    return json.dumps({"corporate_actions": groups, "next_page_token": None}).encode()


def test_there_is_a_minimal_item_for_every_documented_type() -> None:
    assert set(MINIMAL) == set(RESPONSE_KEYS)


@pytest.mark.parametrize("key", sorted(MINIMAL))
def test_each_documented_type_parses_from_its_own_key(key: str) -> None:
    parsed = parse_alpaca_corporate_actions(body(**{key: [MINIMAL[key]]}))
    assert parsed.unparsable == 0 and parsed.unknown_types == {}
    (action,) = parsed.actions
    assert action.action_type is RESPONSE_KEYS[key] and action.symbol == "S"
    assert action.provider_action_id == "k" and action.process_date == date(2021, 1, 4)


def test_a_non_split_with_rates_has_no_split_ratio() -> None:
    action = parse_item("alpaca", CorporateActionType.UNIT_SPLIT, MINIMAL["unit_splits"])
    assert action.old_rate == 1 and action.new_rate == 1 and action.split_ratio is None
    spin = parse_item(
        "alpaca", CorporateActionType.SPIN_OFF, {**MINIMAL["spin_offs"], "old_rate": 1}
    )
    assert spin.split_ratio is None


def test_the_cash_rate_of_a_stock_and_cash_merger_is_kept_apart_from_rate() -> None:
    action = parse_item(
        "alpaca", CorporateActionType.STOCK_AND_CASH_MERGER, MINIMAL["stock_and_cash_mergers"]
    )
    assert action.cash_rate == Decimal("2.5") and action.rate is None


@pytest.mark.parametrize("cusip", ["", "   ", 12345, None])
def test_a_cusip_that_is_not_a_real_string_is_empty(cusip: object) -> None:
    item = {**MINIMAL["cash_dividends"], "cusip": cusip}
    assert parse_item("alpaca", CorporateActionType.CASH_DIVIDEND, item).cusip is None


@pytest.mark.parametrize("field", ["ex_date", "record_date", "payable_date", "effective_date"])
def test_a_date_that_is_not_a_string_is_an_unreadable_item_not_a_missing_date(field: str) -> None:
    item = {**MINIMAL["cash_dividends"], field: 20210105}
    parsed = parse_alpaca_corporate_actions(body(cash_dividends=[item]))
    assert parsed.actions == [] and parsed.unparsable == 1


def test_an_empty_date_string_is_a_missing_date() -> None:
    item = {**MINIMAL["cash_dividends"], "record_date": ""}
    assert parse_item("alpaca", CorporateActionType.CASH_DIVIDEND, item).record_date is None


class TestTheStoredCopyOfTheProvidersObject:
    def test_one_number_written_two_ways_is_one_content_hash(self) -> None:
        a = parse_item(
            "alpaca",
            CorporateActionType.FORWARD_SPLIT,
            {**MINIMAL["forward_splits"], "new_rate": 4},
        )
        raw = (
            b'{"corporate_actions": {"forward_splits": [{"id": "k", "symbol": "S", "cusip": "c", '
            b'"new_rate": 4.00, "old_rate": 1, "process_date": "2021-01-04", '
            b'"ex_date": "2021-01-05"}]}}'
        )
        b = parse_alpaca_corporate_actions(raw).actions[0]
        same = parse_item(
            "alpaca",
            CorporateActionType.FORWARD_SPLIT,
            {**MINIMAL["forward_splits"], "new_rate": 4},
        )
        assert a.content_hash == same.content_hash
        assert b.details["new_rate"] == "4" and a.details["new_rate"] == "4"

    def test_a_decimal_keeps_its_value_but_loses_trailing_zeros(self) -> None:
        raw = (
            b'{"corporate_actions": {"cash_dividends": [{"id": "k", "symbol": "S", "cusip": "c", '
            b'"rate": 0.2200, "process_date": "2021-01-04", "ex_date": "2021-01-05"}]}}'
        )
        assert parse_alpaca_corporate_actions(raw).actions[0].details["rate"] == "0.22"

    def test_a_boolean_stays_a_boolean(self) -> None:
        item = {**MINIMAL["cash_dividends"], "special": True, "foreign": False}
        details = parse_item("alpaca", CorporateActionType.CASH_DIVIDEND, item).details
        assert details["special"] is True and details["foreign"] is False

    def test_numbers_inside_a_list_are_normalised_too(self) -> None:
        raw = (
            b'{"corporate_actions": {"reorganizations": [{"id": "k", "symbol": "S", "cusip": "c", '
            b'"process_date": "2021-01-04", "effective_date": "2021-01-06", "cash_rate": 1.50, '
            b'"stock_movements": [{"symbol": "T", "cusip": "d", "new_rate": 2.0, '
            b'"source_rate": 3}]}]}}'
        )
        details = parse_alpaca_corporate_actions(raw).actions[0].details
        assert details["cash_rate"] == "1.5"
        assert details["stock_movements"] == [
            {"symbol": "T", "cusip": "d", "new_rate": "2", "source_rate": "3"}
        ]
