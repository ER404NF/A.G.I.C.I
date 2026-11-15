"""Reading Alpaca's asset list and planning the provider mapping (CLOSEOUT 03-02; ADR-0088).

The bodies are SYNTHETIC, written from the field lists on Alpaca's documentation page (read
2026-11-06): none was captured from the service. No database."""

from __future__ import annotations

import json
from typing import Any

import pytest

from trading_platform.instruments.alpaca_mapping import (
    EXCHANGE_TO_MIC,
    WARNING_AMBIGUOUS,
    WARNING_CONFLICT,
    AlpacaAsset,
    AlpacaAssetsError,
    ExistingMapping,
    InstrumentRef,
    parse_alpaca_assets,
    plan_alpaca_mapping,
)


def asset(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "904837e3-3b76-47ec-b432-046db621571b",
        "class": "us_equity",
        "exchange": "NASDAQ",
        "symbol": "AAPL",
        "name": "Apple Inc. Common Stock",
        "status": "active",
        "tradable": True,
        "marginable": True,
        "shortable": True,
        "fractionable": True,
        "easy_to_borrow": True,
        "borrow_status": "easy_to_borrow",
        "cusip": "037833100",
        "attributes": ["has_options", "overnight_tradable"],
    }
    base.update(overrides)
    return base


def body(*assets: dict[str, Any]) -> bytes:
    return json.dumps(list(assets)).encode()


def parsed(*items: dict[str, Any]) -> list[AlpacaAsset]:
    return parse_alpaca_assets(body(*items)).assets


class TestReadingTheAnswer:
    def test_every_documented_field_is_read(self) -> None:
        (a,) = parsed(asset())
        assert (a.asset_id, a.asset_class, a.exchange, a.symbol) == (
            "904837e3-3b76-47ec-b432-046db621571b",
            "us_equity",
            "NASDAQ",
            "AAPL",
        )
        assert (a.name, a.status) == ("Apple Inc. Common Stock", "active")
        assert (a.tradable, a.marginable, a.shortable, a.fractionable) == (True, True, True, True)
        assert (a.cusip, a.borrow_status) == ("037833100", "easy_to_borrow")
        assert a.attributes == ("has_options", "overnight_tradable")

    def test_the_optional_fields_may_be_absent_or_null(self) -> None:
        item = asset(cusip=None, borrow_status=None, attributes=None)
        (a,) = parsed(item)
        assert (a.cusip, a.borrow_status, a.attributes) == (None, None, ())
        bare = {
            k: v for k, v in asset().items() if k not in ("cusip", "borrow_status", "attributes")
        }
        assert parsed(bare)[0].cusip is None

    def test_the_metadata_is_what_the_row_stores(self) -> None:
        (a,) = parsed(asset())
        assert a.metadata() == {
            "name": "Apple Inc. Common Stock",
            "marginable": True,
            "shortable": True,
            "fractionable": True,
            "attributes": ["has_options", "overnight_tradable"],
            "cusip": "037833100",
            "borrow_status": "easy_to_borrow",
        }
        (bare,) = parsed(asset(cusip=None, borrow_status=None))
        assert "cusip" not in bare.metadata() and "borrow_status" not in bare.metadata()

    @pytest.mark.parametrize("field", ["id", "class", "exchange", "symbol", "name", "status"])
    def test_a_missing_or_blank_text_field_makes_the_asset_unreadable(self, field: str) -> None:
        for broken in ({field: None}, {field: ""}, {field: "  "}, {field: 5}):
            result = parse_alpaca_assets(body(asset(**broken), asset(id="ok-1", symbol="MSFT")))
            assert result.unparsable == 1 and [a.symbol for a in result.assets] == ["MSFT"]

    @pytest.mark.parametrize("field", ["tradable", "marginable", "shortable", "fractionable"])
    def test_a_flag_that_is_not_a_real_boolean_makes_it_unreadable(self, field: str) -> None:
        for broken in ({field: None}, {field: "true"}, {field: 1}):
            assert parse_alpaca_assets(body(asset(**broken))).unparsable == 1

    @pytest.mark.parametrize("attributes", ["has_options", [1], [None], {"a": 1}])
    def test_attributes_that_are_not_a_list_of_words_make_it_unreadable(
        self, attributes: Any
    ) -> None:
        assert parse_alpaca_assets(body(asset(attributes=attributes))).unparsable == 1

    def test_an_item_that_is_not_an_object_is_counted(self) -> None:
        result = parse_alpaca_assets(json.dumps([asset(), "x", 5, None]).encode())
        assert len(result.assets) == 1 and result.unparsable == 3
        assert result.warnings == ["3 asset(s) could not be read and were skipped"]

    def test_one_asset_id_is_one_asset(self) -> None:
        result = parse_alpaca_assets(body(asset(), asset(symbol="OTHER")))
        assert [a.symbol for a in result.assets] == ["AAPL"] and result.unparsable == 1

    @pytest.mark.parametrize("raw", [b"not json", b"{}", b'{"assets": []}', b'"x"', b"5", b"null"])
    def test_anything_but_an_array_is_refused(self, raw: bytes) -> None:
        with pytest.raises(AlpacaAssetsError):
            parse_alpaca_assets(raw)

    def test_an_empty_array_is_a_valid_empty_answer(self) -> None:
        result = parse_alpaca_assets(b"[]")
        assert result.assets == [] and result.unparsable == 0 and result.warnings == []


def ref(symbol: str, mic: str | None, instrument_id: str = "i1") -> InstrumentRef:
    return InstrumentRef(instrument_id, symbol, mic)


def existing(asset_id: str, instrument_id: str, **overrides: Any) -> ExistingMapping:
    base: dict[str, Any] = {
        "asset_id": asset_id,
        "instrument_id": instrument_id,
        "symbol": "AAPL",
        "status": "active",
        "tradable": True,
        "exchange": "NASDAQ",
        "asset_class": "us_equity",
        "metadata": parsed(asset())[0].metadata(),
    }
    base.update(overrides)
    return ExistingMapping(**base)


A = parsed(asset())[0]


class TestPlanning:
    def test_the_exchange_table_is_the_documented_us_equity_venues(self) -> None:
        assert dict(EXCHANGE_TO_MIC) == {
            "NASDAQ": "XNAS",
            "NYSE": "XNYS",
            "AMEX": "XASE",
            "ARCA": "ARCX",
            "NYSEARCA": "ARCX",
            "BATS": "BATS",
        }

    def test_a_listing_on_the_same_venue_with_the_same_symbol_is_mapped(self) -> None:
        plan = plan_alpaca_mapping([A], [ref("AAPL", "XNAS")], [])
        assert plan.creates == [(A, "i1")] and plan.summary()["created"] == 1

    def test_the_symbol_matches_across_share_class_spellings(self) -> None:
        for spelled in ("BRK.B", "BRK-B", "BRK/B", "brk b"):
            (a,) = parsed(asset(id=f"id-{spelled}", symbol=spelled, exchange="NYSE"))
            plan = plan_alpaca_mapping([a], [ref("BRK.B", "XNYS")], [])
            assert len(plan.creates) == 1, spelled

    def test_the_venue_must_agree_the_symbol_alone_is_not_enough(self) -> None:
        plan = plan_alpaca_mapping([A], [ref("AAPL", "XNYS")], [])  # Alpaca says NASDAQ
        assert plan.creates == [] and plan.unmatched == 1

    def test_an_instrument_with_no_venue_is_never_matched(self) -> None:
        plan = plan_alpaca_mapping([A], [ref("AAPL", None)], [])
        assert plan.creates == [] and plan.unmatched == 1

    def test_an_exchange_without_a_venue_mapping_is_counted_and_left_alone(self) -> None:
        (otc,) = parsed(asset(id="o1", symbol="PINK", exchange="OTC"))
        (txse,) = parsed(asset(id="t1", symbol="TEX", exchange="TXSE"))
        plan = plan_alpaca_mapping([otc, txse, otc], [ref("PINK", "XNAS")], [])
        assert plan.creates == [] and plan.unmatched == 0
        assert plan.unmapped_exchange == {"OTC": 2, "TXSE": 1}
        assert plan.summary()["unmapped_exchange"] == 3

    def test_an_unlisted_symbol_is_unmatched_not_created(self) -> None:
        plan = plan_alpaca_mapping([A], [ref("MSFT", "XNAS")], [])
        assert plan.creates == [] and plan.unmatched == 1

    def test_two_instruments_for_one_asset_are_ambiguous_and_never_guessed(self) -> None:
        plan = plan_alpaca_mapping([A], [ref("AAPL", "XNAS", "i1"), ref("AAPL", "XNAS", "i2")], [])
        assert plan.creates == [] and plan.summary()["ambiguous"] == 1
        assert (
            plan.warnings[0].code == WARNING_AMBIGUOUS and plan.warnings[0].asset_id == A.asset_id
        )

    def test_an_asset_already_mapped_to_another_instrument_is_a_conflict_not_a_relink(self) -> None:
        plan = plan_alpaca_mapping([A], [ref("AAPL", "XNAS", "i2")], [existing(A.asset_id, "i1")])
        assert plan.creates == plan.updates == plan.unchanged == []
        assert plan.warnings[0].code == WARNING_CONFLICT and plan.summary()["conflicts"] == 1

    def test_an_asset_seen_again_unchanged_is_not_an_update(self) -> None:
        plan = plan_alpaca_mapping([A], [ref("AAPL", "XNAS")], [existing(A.asset_id, "i1")])
        assert plan.unchanged == [(A, "i1")] and plan.updates == [] and plan.creates == []

    @pytest.mark.parametrize(
        "change",
        [
            {"symbol": "AAPL.OLD"},
            {"status": "inactive"},
            {"tradable": False},
            {"exchange": "NYSE"},
            {"asset_class": "crypto"},
            {"metadata": {"name": "Old name"}},
        ],
    )
    def test_any_changed_field_is_an_update(self, change: dict[str, Any]) -> None:
        plan = plan_alpaca_mapping(
            [A], [ref("AAPL", "XNAS")], [existing(A.asset_id, "i1", **change)]
        )
        assert plan.updates == [(A, "i1")] and plan.unchanged == []

    def test_a_mapping_alpaca_no_longer_lists_is_counted_and_kept(self) -> None:
        old = existing("gone-id", "i9")
        plan = plan_alpaca_mapping([A], [ref("AAPL", "XNAS")], [old, existing(A.asset_id, "i1")])
        assert plan.not_listed_now == 1 and plan.summary()["not_listed_now"] == 1

    def test_an_inactive_asset_is_still_mapped_with_its_status(self) -> None:
        (inactive,) = parsed(asset(status="inactive", tradable=False))
        plan = plan_alpaca_mapping([inactive], [ref("AAPL", "XNAS")], [])
        assert plan.creates[0][0].status == "inactive"

    def test_the_summary_counts_everything(self) -> None:
        other = parsed(asset(id="m1", symbol="MSFT"))[0]
        plan = plan_alpaca_mapping(
            [A, other], [ref("AAPL", "XNAS", "i1")], [existing("gone", "i7")]
        )
        assert plan.summary() == {
            "created": 1,
            "updated": 0,
            "unchanged": 0,
            "unmatched": 1,
            "unmapped_exchange": 0,
            "not_listed_now": 1,
            "ambiguous": 0,
            "conflicts": 0,
        }


class TestMoreReading:
    def test_text_fields_are_trimmed(self) -> None:
        (a,) = parsed(
            asset(symbol="  AAPL ", name=" Apple ", exchange=" NASDAQ ", status=" active ")
        )
        assert (a.symbol, a.name, a.exchange, a.status) == ("AAPL", "Apple", "NASDAQ", "active")

    @pytest.mark.parametrize("value", ["", "   ", 12345, True, ["x"]])
    def test_a_cusip_or_borrow_status_that_is_not_a_real_word_is_empty(self, value: Any) -> None:
        (a,) = parsed(asset(cusip=value, borrow_status=value))
        assert a.cusip is None and a.borrow_status is None

    def test_the_instruments_own_spelling_is_matched_by_its_normalised_form(self) -> None:
        (a,) = parsed(asset(id="b1", symbol="BRK.B", exchange="NYSE"))
        for spelled in ("BRK-B", "BRK/B", "brk b"):
            plan = plan_alpaca_mapping([a], [ref(spelled, "XNYS")], [])
            assert len(plan.creates) == 1, spelled
