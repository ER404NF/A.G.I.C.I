"""Reading Alpaca's corporate-actions answer (CLOSEOUT 04-06; ADR-0085; M4.41).

The bodies are SYNTHETIC, written from the field lists on Alpaca's documentation page (read
2026-11-06): none was captured from the service."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from trading_platform.marketdata.corporate_actions import (
    REQUEST_TYPES,
    RESPONSE_KEYS,
    SPLIT_TYPES,
    CorporateActionError,
    CorporateActionType,
    parse_alpaca_corporate_actions,
    parse_item,
)

FORWARD = {
    "id": "fs-1",
    "symbol": "AAPL",
    "cusip": "037833100",
    "new_rate": 4,
    "old_rate": 1,
    "process_date": "2020-08-31",
    "ex_date": "2020-08-31",
    "record_date": "2020-08-24",
    "payable_date": "2020-08-28",
}
REVERSE = {
    "id": "rs-1",
    "symbol": "XYZ",
    "old_cusip": "111111111",
    "new_cusip": "222222222",
    "new_rate": 1,
    "old_rate": 10,
    "process_date": "2021-03-01",
    "ex_date": "2021-03-02",
}
CASH = {
    "id": "cd-1",
    "symbol": "AAPL",
    "cusip": "037833100",
    "rate": 0.22,
    "special": False,
    "foreign": False,
    "process_date": "2021-02-05",
    "ex_date": "2021-02-05",
}


def body(**groups: list[dict[str, Any]]) -> bytes:
    return json.dumps({"corporate_actions": groups, "next_page_token": None}).encode()


class TestTheTypeTables:
    def test_every_response_key_has_one_request_type_and_back(self) -> None:
        assert set(RESPONSE_KEYS.values()) == set(CorporateActionType) == set(REQUEST_TYPES)
        assert len(RESPONSE_KEYS) == len(CorporateActionType) == 16

    def test_the_request_spellings_are_the_documented_singulars(self) -> None:
        assert REQUEST_TYPES[CorporateActionType.FORWARD_SPLIT] == "forward_split"
        assert REQUEST_TYPES[CorporateActionType.STOCK_AND_CASH_MERGER] == "stock_and_cash_merger"
        assert RESPONSE_KEYS["forward_splits"] is CorporateActionType.FORWARD_SPLIT

    def test_only_the_two_splits_change_the_share_count(self) -> None:
        assert SPLIT_TYPES == {CorporateActionType.FORWARD_SPLIT, CorporateActionType.REVERSE_SPLIT}


class TestOneItem:
    def test_a_forward_split_keeps_every_stated_date_and_rate_exactly(self) -> None:
        action = parse_alpaca_corporate_actions(body(forward_splits=[FORWARD])).actions[0]
        assert (action.provider_id, action.provider_action_id) == ("alpaca", "fs-1")
        assert action.action_type is CorporateActionType.FORWARD_SPLIT
        assert (action.symbol, action.cusip) == ("AAPL", "037833100")
        assert action.ex_date == date(2020, 8, 31) == action.effective_date
        assert (action.record_date, action.payable_date) == (date(2020, 8, 24), date(2020, 8, 28))
        assert action.process_date == date(2020, 8, 31)
        assert (action.old_rate, action.new_rate) == (Decimal(1), Decimal(4))
        assert action.split_ratio == Decimal(4)
        assert action.provider_created_at is None  # the provider states none

    def test_a_reverse_split_uses_the_symbol_and_the_old_cusip(self) -> None:
        action = parse_alpaca_corporate_actions(body(reverse_splits=[REVERSE])).actions[0]
        assert (action.symbol, action.cusip) == ("XYZ", "111111111")
        assert action.split_ratio == Decimal("0.1")
        assert action.effective_date == date(2021, 3, 2)

    def test_a_dividend_rate_stays_a_decimal_with_its_own_digits(self) -> None:
        action = parse_alpaca_corporate_actions(body(cash_dividends=[CASH])).actions[0]
        assert action.rate == Decimal("0.22") and action.split_ratio is None
        assert action.details["rate"] == "0.22"  # the stored copy is exact text, never a float

    @pytest.mark.parametrize(
        ("key", "item", "symbol", "cusip"),
        [
            (
                "name_changes",
                {
                    "id": "n",
                    "old_symbol": "OLD",
                    "old_cusip": "c1",
                    "new_symbol": "NEW",
                    "new_cusip": "c2",
                    "process_date": "2021-01-04",
                },
                "OLD",
                "c1",
            ),
            (
                "spin_offs",
                {
                    "id": "s",
                    "source_symbol": "PARENT",
                    "source_cusip": "c3",
                    "source_rate": 1,
                    "new_symbol": "KID",
                    "new_cusip": "c4",
                    "new_rate": 1,
                    "process_date": "2021-01-04",
                    "ex_date": "2021-01-05",
                },
                "PARENT",
                "c3",
            ),
            (
                "cash_mergers",
                {
                    "id": "m",
                    "acquiree_symbol": "TARGET",
                    "acquiree_cusip": "c5",
                    "rate": 12.5,
                    "process_date": "2021-01-04",
                    "effective_date": "2021-01-08",
                },
                "TARGET",
                "c5",
            ),
            (
                "unit_splits",
                {
                    "id": "u",
                    "old_symbol": "UNIT",
                    "old_cusip": "c6",
                    "old_rate": 1,
                    "new_symbol": "SH",
                    "new_cusip": "c7",
                    "new_rate": 1,
                    "alternate_symbol": "WT",
                    "alternate_cusip": "c8",
                    "alternate_rate": 1,
                    "process_date": "2021-01-04",
                    "effective_date": "2021-01-06",
                },
                "UNIT",
                "c6",
            ),
            (
                "worthless_removals",
                {"id": "w", "symbol": "DEAD", "cusip": "c9", "process_date": "2021-01-04"},
                "DEAD",
                "c9",
            ),
        ],
    )
    def test_each_type_names_the_security_it_is_about(
        self, key: str, item: dict[str, Any], symbol: str, cusip: str
    ) -> None:
        parsed = parse_alpaca_corporate_actions(body(**{key: [item]}))
        assert parsed.unparsable == 0
        assert (parsed.actions[0].symbol, parsed.actions[0].cusip) == (symbol, cusip)

    def test_the_providers_own_effective_date_wins_over_the_ex_date(self) -> None:
        item = {
            "id": "x",
            "symbol": "ABC",
            "cusip": "c",
            "process_date": "2021-01-04",
            "ex_date": "2021-01-05",
            "effective_date": "2021-01-07",
            "rate": 1,
        }
        action = parse_item("alpaca", CorporateActionType.STOCK_DIVIDEND, item)
        assert (action.ex_date, action.effective_date) == (date(2021, 1, 5), date(2021, 1, 7))

    def test_the_symbol_is_upper_cased_and_trimmed(self) -> None:
        action = parse_item(
            "alpaca",
            CorporateActionType.WORTHLESS_REMOVAL,
            {"id": "w", "symbol": " brk.b ", "process_date": "2021-01-04"},
        )
        assert action.symbol == "BRK.B" and action.cusip is None

    def test_the_content_hash_is_stable_and_follows_the_content(self) -> None:
        a = parse_item("alpaca", CorporateActionType.FORWARD_SPLIT, FORWARD)
        b = parse_item(
            "alpaca", CorporateActionType.FORWARD_SPLIT, dict(reversed(list(FORWARD.items())))
        )
        c = parse_item("alpaca", CorporateActionType.FORWARD_SPLIT, {**FORWARD, "new_rate": 5})
        assert a.content_hash == b.content_hash != c.content_hash


class TestAnItemThatCannotBeRead:
    @pytest.mark.parametrize(
        "item",
        [
            "not an object",
            {"symbol": "AAPL", "process_date": "2020-01-01"},  # no id
            {"id": " ", "symbol": "AAPL", "process_date": "2020-01-01"},
            {"id": "a", "process_date": "2020-01-01"},  # no symbol
            {"id": "a", "symbol": "", "process_date": "2020-01-01"},
            {"id": "a", "symbol": "AAPL"},  # no process_date
            {"id": "a", "symbol": "AAPL", "process_date": "2020-13-45"},
            {"id": "a", "symbol": "AAPL", "process_date": 20200101},
            {"id": "a", "symbol": "AAPL", "process_date": "2020-01-01", "rate": "lots"},
            {"id": "a", "symbol": "AAPL", "process_date": "2020-01-01", "rate": True},
            {"id": "a", "symbol": "AAPL", "process_date": "2020-01-01", "rate": "NaN"},
        ],
    )
    def test_it_is_refused_with_a_plain_error(self, item: object) -> None:
        with pytest.raises(CorporateActionError):
            parse_item("alpaca", CorporateActionType.STOCK_DIVIDEND, item)

    def test_the_rest_of_the_page_is_kept_and_the_bad_one_is_counted(self) -> None:
        parsed = parse_alpaca_corporate_actions(
            body(
                forward_splits=[FORWARD, {"id": "broken", "symbol": "AAPL"}], cash_dividends=[CASH]
            )
        )
        assert [a.provider_action_id for a in parsed.actions] == ["fs-1", "cd-1"]
        assert parsed.unparsable == 1 and "1 item(s) could not be read" in parsed.warnings[0]

    def test_a_type_this_build_does_not_know_is_counted_never_dropped_silently(self) -> None:
        parsed = parse_alpaca_corporate_actions(
            body(forward_splits=[FORWARD], tender_offers=[{"id": "t1"}, {"id": "t2"}])
        )
        assert len(parsed.actions) == 1 and parsed.unknown_types == {"tender_offers": 2}
        assert "tender_offers (2)" in parsed.warnings[0]


class TestTheEnvelope:
    def test_the_next_page_token_is_carried(self) -> None:
        raw = json.dumps({"corporate_actions": {}, "next_page_token": "abc"}).encode()
        parsed = parse_alpaca_corporate_actions(raw)
        assert parsed.next_page_token == "abc" and parsed.actions == []

    @pytest.mark.parametrize("token", [None, ""])
    def test_no_token_means_the_last_page(self, token: str | None) -> None:
        raw = json.dumps({"corporate_actions": {}, "next_page_token": token}).encode()
        assert parse_alpaca_corporate_actions(raw).next_page_token is None

    @pytest.mark.parametrize(
        "raw",
        [
            b"not json",
            b"[]",
            b'{"other": 1}',
            b'{"corporate_actions": []}',
            b'{"corporate_actions": {}, "next_page_token": 5}',
            b'{"corporate_actions": {"forward_splits": "x"}}',
        ],
    )
    def test_anything_else_is_refused(self, raw: bytes) -> None:
        with pytest.raises(CorporateActionError):
            parse_alpaca_corporate_actions(raw)

    def test_the_provider_id_can_be_named(self) -> None:
        parsed = parse_alpaca_corporate_actions(body(forward_splits=[FORWARD]), provider_id="other")
        assert parsed.actions[0].provider_id == "other"


class TestTheSplitRatio:
    @pytest.mark.parametrize(
        ("old", "new", "expected"),
        [("1", "4", "4"), ("10", "1", "0.1"), ("2", "3", "1.5"), ("1", "1", "1")],
    )
    def test_shares_after_per_share_before(self, old: str, new: str, expected: str) -> None:
        item = {**FORWARD, "old_rate": old, "new_rate": new}
        assert parse_item("alpaca", CorporateActionType.FORWARD_SPLIT, item).split_ratio == Decimal(
            expected
        )

    @pytest.mark.parametrize(
        "rates", [{"old_rate": 0}, {"new_rate": 0}, {"old_rate": -1}, {"new_rate": None}]
    )
    def test_a_split_without_usable_rates_has_no_ratio(self, rates: dict[str, Any]) -> None:
        item = {**FORWARD, **rates}
        assert parse_item("alpaca", CorporateActionType.FORWARD_SPLIT, item).split_ratio is None
