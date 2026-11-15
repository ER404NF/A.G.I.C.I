"""Pure SEC issuer/CIK enrichment planning (M3.8.1)."""

from __future__ import annotations

from trading_platform.instruments.sec_enrichment import (
    WARNING_AMBIGUOUS,
    WARNING_CIK_CONFLICT,
    InstrumentRef,
    SecRow,
    plan_sec_enrichment,
)


def _row(
    ticker: str,
    cik: str = "0000320193",
    exchange: str | None = "Nasdaq",
    name: str = "Apple Inc.",
    rid: str = "r",
) -> SecRow:
    return SecRow(rid, cik, name, ticker, exchange)


def _ref(
    symbol: str, mic: str | None = "XNAS", iid: str = "i1", linked: str | None = None
) -> InstrumentRef:
    return InstrumentRef(iid, symbol, mic, linked)


def test_one_strong_match_creates_the_issuer_and_links_it() -> None:
    plan = plan_sec_enrichment([_row("AAPL")], [_ref("AAPL")], {})
    assert plan.new_issuers == {"0000320193": "Apple Inc."}
    assert plan.links == [("0000320193", "i1")]
    assert plan.summary()["unmatched"] == 0


def test_share_classes_share_one_issuer_but_stay_two_instruments() -> None:
    plan = plan_sec_enrichment(
        [
            _row("BRK-A", "0001067983", "NYSE", "BERKSHIRE HATHAWAY INC"),
            _row("BRK-B", "0001067983", "NYSE", "BERKSHIRE HATHAWAY INC"),
        ],
        [_ref("BRK.A", "XNYS", "a"), _ref("BRK.B", "XNYS", "b")],
        {},
    )
    assert list(plan.new_issuers) == ["0001067983"]  # ONE issuer
    assert sorted(plan.links) == [("0001067983", "a"), ("0001067983", "b")]  # two links


def test_no_sec_match_keeps_the_listing_without_a_cik() -> None:
    plan = plan_sec_enrichment([_row("ZZZZ")], [_ref("AAPL")], {})
    assert plan.unmatched == 1 and plan.links == [] and plan.new_issuers == {}


def test_exchange_context_disambiguates_a_shared_ticker() -> None:
    refs = [_ref("DUP", "XNYS", "nyse"), _ref("DUP", "XNAS", "nasdaq")]
    plan = plan_sec_enrichment([_row("DUP", exchange="NYSE")], refs, {})
    assert plan.links == [("0000320193", "nyse")]


def test_ambiguity_is_reported_never_guessed() -> None:
    refs = [_ref("DUP", "XNYS", "nyse"), _ref("DUP", "XNAS", "nasdaq")]
    for exchange in (None, "OTC"):  # no usable venue context
        plan = plan_sec_enrichment([_row("DUP", exchange=exchange)], refs, {})
        assert plan.links == []
        assert [w.code for w in plan.warnings] == [WARNING_AMBIGUOUS]


def test_an_unmapped_exchange_still_matches_when_the_ticker_is_unique() -> None:
    plan = plan_sec_enrichment([_row("AAPL", exchange="OTC")], [_ref("AAPL")], {})
    assert plan.links == [("0000320193", "i1")]


def test_a_conflicting_existing_cik_is_reported_not_relinked() -> None:
    plan = plan_sec_enrichment(
        [_row("AAPL", "0000000001")],
        [_ref("AAPL", linked="0000320193")],
        {"0000320193": "Apple Inc."},
    )
    assert plan.links == [] and plan.new_issuers == {}
    assert [w.code for w in plan.warnings] == [WARNING_CIK_CONFLICT]


def test_rerunning_is_idempotent() -> None:
    plan = plan_sec_enrichment(
        [_row("AAPL")], [_ref("AAPL", linked="0000320193")], {"0000320193": "Apple Inc."}
    )
    assert plan.links == [] and plan.new_issuers == {} and plan.already_linked == 1


def test_an_existing_issuer_is_reused_and_a_renamed_one_is_updated() -> None:
    plan = plan_sec_enrichment(
        [_row("AAPL", name="Apple Computer Holdings")],
        [_ref("AAPL")],
        {"0000320193": "Apple Inc."},
    )
    assert plan.new_issuers == {}  # reused, not duplicated
    assert plan.renamed_issuers == {"0000320193": "Apple Computer Holdings"}
    assert plan.links == [("0000320193", "i1")]


def test_punctuation_variants_match_through_the_us_normalizer() -> None:
    plan = plan_sec_enrichment([_row("BRK-B", exchange="NYSE")], [_ref("BRK.B", "XNYS")], {})
    assert len(plan.links) == 1
