"""Coinbase / ECB / Treasury parsing and planning (M3 tests 017-022). Synthetic fixtures."""

from __future__ import annotations

import json
from datetime import date

import pytest

from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.normalization import CryptoPairNormalizer
from trading_platform.instruments.parsers.common import NotADataFileError, SchemaMismatchError
from trading_platform.instruments.parsers.reference import (
    parse_coinbase_products,
    parse_ecb_series,
    parse_treasury_auctions,
)
from trading_platform.instruments.reference_reconcile import (
    WARNING_PROTECTED_LIFECYCLE,
    ExistingRef,
    RefRow,
    plan_reference,
)


def _cb(*products: dict) -> bytes:  # type: ignore[type-arg]
    return json.dumps({"products": list(products)}).encode()


def _product(base: str, quote: str, **kw: object) -> dict:  # type: ignore[type-arg]
    return {
        "product_id": f"{base}-{quote}",
        "base_currency_id": base,
        "quote_currency_id": quote,
        "base_name": {"BTC": "Bitcoin"}.get(base, base),
        "status": "online",
        "trading_disabled": False,
        "product_type": "SPOT",
        **kw,
    }


def test_coinbase_keeps_usd_usdc_and_usdt_pairs_distinct() -> None:
    result = parse_coinbase_products(
        _cb(_product("BTC", "USD"), _product("BTC", "USDC"), _product("BTC", "USDT"))
    )
    assert [r.symbol for r in result.records] == ["BTC-USD", "BTC-USDC", "BTC-USDT"]
    assert {r.quote_currency for r in result.records} == {"USD", "USDC", "USDT"}
    first = result.records[0]
    assert first.instrument_type == "CRYPTO_SPOT_PAIR" and first.venue_name == "Coinbase"
    assert first.identifiers == (("COINBASE_PRODUCT_ID", "BTC-USD"),)
    assert first.name == "Bitcoin / USD" and first.tradable is True


def test_coinbase_offline_products_are_inactive_and_futures_are_out_of_scope() -> None:
    result = parse_coinbase_products(
        _cb(
            _product("ETH", "USD", trading_disabled=True),
            _product("SOL", "USD", status="offline"),
            _product("BTC", "USD", product_type="FUTURE"),
        )
    )
    assert [(r.symbol, r.lifecycle, r.tradable) for r in result.records] == [
        ("ETH-USD", "INACTIVE", False),
        ("SOL-USD", "INACTIVE", False),
    ]
    assert result.total_rows == 2 and result.unparsable == 0


def test_coinbase_bad_rows_are_counted_not_guessed() -> None:
    result = parse_coinbase_products(
        _cb(
            _product("BTC", "USD"),
            {**_product("ETH", "USD"), "product_id": "ETH-EUR"},  # id disagrees with base/quote
            _product("BTC", "USD"),  # duplicate
            {"product_id": "X"},
        )
    )
    assert [r.symbol for r in result.records] == ["BTC-USD"] and result.unparsable == 3


@pytest.mark.parametrize("body", [b"<html>blocked</html>", b"not json", b""])
def test_coinbase_html_and_garbage_are_not_data(body: bytes) -> None:
    with pytest.raises(NotADataFileError):
        parse_coinbase_products(body)


def test_coinbase_schema_mismatch() -> None:
    with pytest.raises(SchemaMismatchError):
        parse_coinbase_products(b'{"items": []}')


ECB_HEADER = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,OBS_VALUE"


def _ecb(*rows: str) -> bytes:
    return ("\n".join([ECB_HEADER, *rows]) + "\n").encode()


def test_ecb_yields_euro_reference_pairs_only_and_they_are_not_tradable() -> None:
    result = parse_ecb_series(
        _ecb(
            "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,",
            "EXR.D.JPY.EUR.SP00.A,D,JPY,EUR,SP00,A,",
            "EXR.M.USD.EUR.SP00.A,M,USD,EUR,SP00,A,",  # monthly duplicate of USD
            "EXR.D.USD.EUR.SP00.E,D,USD,EUR,SP00,E,",  # end-of-period suffix
            "EXR.D.USD.GBP.SP00.A,D,USD,GBP,SP00,A,",  # a cross, not euro-based
        )
    )
    assert [(r.symbol, r.instrument_type) for r in result.records] == [
        ("EUR/USD", "FX_REFERENCE_PAIR"),
        ("EUR/JPY", "FX_REFERENCE_PAIR"),
    ]
    assert all(r.tradable is False and r.base_currency == "EUR" for r in result.records)
    assert result.unparsable == 0


def test_ecb_wrong_header_and_bad_rows() -> None:
    with pytest.raises(SchemaMismatchError, match="CURRENCY_DENOM"):
        parse_ecb_series(b"KEY,FREQ\nx,D\n")
    result = parse_ecb_series(_ecb("EXR.D.US.EUR.SP00.A,D,US,EUR,SP00,A,", "k,D,EUR,EUR,SP00,A,"))
    assert result.records == [] and result.unparsable == 2


def _treasury(*rows: dict) -> bytes:  # type: ignore[type-arg]
    return json.dumps({"data": list(rows)}).encode()


def _auction(cusip: str, kind: str, term: str, auction: str, maturity: str, **kw: object) -> dict:  # type: ignore[type-arg]
    return {
        "cusip": cusip,
        "security_type": kind,
        "security_term": term,
        "auction_date": auction,
        "maturity_date": maturity,
        **kw,
    }


def test_treasury_reopenings_share_one_instrument_and_cusip_is_the_identifier() -> None:
    result = parse_treasury_auctions(
        _treasury(
            _auction("91282CJL6", "Note", "10-Year", "2024-01-10", "2034-02-15"),
            _auction(
                "91282CJL6", "Note", "9-Year 10-Month", "2024-03-12", "2034-02-15", reopening="Yes"
            ),
            _auction("912797XY0", "Bill", "26-Week", "2026-09-14", "2027-03-18"),
        )
    )
    by_symbol = {r.symbol: r for r in result.records}
    assert sorted(by_symbol) == ["912797XY0", "91282CJL6"]  # 3 auctions, 2 securities
    note = by_symbol["91282CJL6"]
    assert note.instrument_type == "TREASURY_NOTE" and note.identifiers == (("CUSIP", "91282CJL6"),)
    assert "9-Year 10-Month" in note.name  # the latest auction's description
    assert by_symbol["912797XY0"].instrument_type == "TREASURY_BILL"


def test_treasury_tips_and_frn_follow_the_securitys_own_flags() -> None:
    result = parse_treasury_auctions(
        _treasury(
            _auction(
                "91282CKA8",
                "Note",
                "5-Year",
                "2026-04-23",
                "2031-04-15",
                inflation_index_security="Yes",
            ),
            _auction(
                "91282CKB6", "Note", "2-Year", "2026-04-29", "2028-04-30", floating_rate="Yes"
            ),
            _auction("912810TT5", "Bond", "30-Year", "2026-05-14", "2056-05-15"),
        )
    )
    assert {r.symbol: r.instrument_type for r in result.records} == {
        "91282CKA8": "TREASURY_TIPS",
        "91282CKB6": "TREASURY_FRN",
        "912810TT5": "TREASURY_BOND",
    }


def test_treasury_bad_rows_and_schema() -> None:
    with pytest.raises(SchemaMismatchError):
        parse_treasury_auctions(b'{"rows": []}')
    result = parse_treasury_auctions(
        _treasury(
            _auction("BAD", "Note", "10-Year", "2026-01-01", "2036-01-01"),
            _auction("91282CJL6", "Widget", "10-Year", "2026-01-01", "2036-01-01"),
            _auction("91282CJL7", "Note", "10-Year", "2026-01-01", "not-a-date"),
        )
    )
    assert result.records == [] and result.unparsable == 3


TODAY = date(2026, 9, 21)
CRYPTO = CryptoPairNormalizer()


def _row(symbol: str = "BTC-USD", **kw: object) -> RefRow:
    base: dict[str, object] = {
        "symbol": symbol,
        "name": "Bitcoin / USD",
        "instrument_type": InstrumentType.CRYPTO_SPOT_PAIR,
        "lifecycle": LifecycleStatus.ACTIVE,
    }
    base.update(kw)
    return RefRow(**base)  # type: ignore[arg-type]


def _existing(**kw: object) -> ExistingRef:
    base: dict[str, object] = {
        "instrument_id": "i1",
        "name": "Bitcoin / USD",
        "instrument_type": InstrumentType.CRYPTO_SPOT_PAIR,
        "lifecycle": LifecycleStatus.ACTIVE,
        "maturity_date": None,
    }
    base.update(kw)
    return ExistingRef(**base)  # type: ignore[arg-type]


def test_planner_creates_updates_and_is_idempotent() -> None:
    plan = plan_reference(
        [_row(), _row("ETH-USD")], {"BTC-USD": _existing()}, normalize=CRYPTO, today=TODAY
    )
    assert [r.symbol for r, _ in plan.creates] == ["ETH-USD"] and plan.unchanged == 1
    renamed = plan_reference(
        [_row(name="Bitcoin (BTC) / USD")], {"BTC-USD": _existing()}, normalize=CRYPTO, today=TODAY
    )
    assert renamed.updates[0].new_name == "Bitcoin (BTC) / USD"


def test_planner_matches_pair_spellings_but_keeps_quote_assets_apart() -> None:
    existing = {"BTC-USD": _existing()}
    same = plan_reference([_row("btc/usd")], existing, normalize=CRYPTO, today=TODAY)
    assert not same.creates
    other = plan_reference([_row("BTC-USDT")], existing, normalize=CRYPTO, today=TODAY)
    assert [r.symbol for r, _ in other.creates] == ["BTC-USDT"]


def test_a_person_s_delisting_is_never_reactivated_by_a_source() -> None:
    plan = plan_reference(
        [_row()],
        {"BTC-USD": _existing(lifecycle=LifecycleStatus.DELISTED)},
        normalize=CRYPTO,
        today=TODAY,
    )
    assert plan.updates == [] and [w.code for w in plan.warnings] == [WARNING_PROTECTED_LIFECYCLE]


def test_offline_then_online_toggles_a_products_lifecycle() -> None:
    down = plan_reference(
        [_row(lifecycle=LifecycleStatus.INACTIVE)],
        {"BTC-USD": _existing()},
        normalize=CRYPTO,
        today=TODAY,
    )
    assert down.updates[0].lifecycle is LifecycleStatus.INACTIVE
    up = plan_reference(
        [_row()],
        {"BTC-USD": _existing(lifecycle=LifecycleStatus.INACTIVE)},
        normalize=CRYPTO,
        today=TODAY,
    )
    assert up.updates[0].lifecycle is LifecycleStatus.ACTIVE


def test_a_matured_treasury_security_becomes_matured() -> None:
    row = _row(
        "912797XY0", instrument_type=InstrumentType.TREASURY_BILL, maturity_date=date(2026, 9, 1)
    )
    plan = plan_reference([row], {}, normalize=CRYPTO, today=TODAY)
    assert plan.creates[0][1] is LifecycleStatus.MATURED
