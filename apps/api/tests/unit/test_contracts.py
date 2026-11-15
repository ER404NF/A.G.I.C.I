"""Tests for M0 canonical data contracts (spec/tasks/M00/M00-T001..T008).

Covers M0.0 (layering rule is documented) and M0.6.1-M0.6.7 (canonical
schemas), including the M0.36 data-quality and M0.8.9 filing-time
invariants attached to each model.
"""

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from trading_platform.data_sources.contracts import (
    AdjustmentMode,
    Filing,
    FundamentalFact,
    Instrument,
    MacroObservation,
    NewsEventItem,
    OHLCVBar,
    Quote,
    TreasuryYieldPoint,
    TrustClass,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


# --- M00-T001: M0.0 layering rule is documented -----------------------------


def test_data_boundaries_doc_exists_and_states_the_layering_rule() -> None:
    doc = REPO_ROOT / "docs" / "architecture" / "data-boundaries.md"
    assert doc.is_file(), "docs/architecture/data-boundaries.md must exist (M0.0)"
    text = doc.read_text(encoding="utf-8")
    assert "NO FEATURE MAY DIRECTLY CALL A THIRD-PARTY DATA SOURCE" in text


# --- M00-T002: Instrument ----------------------------------------------------


def test_instrument_accepts_a_valid_composite_id() -> None:
    inst = Instrument(
        instrument_id="US:NASDAQ:AAPL",
        symbol="AAPL",
        name="Apple Inc.",
        asset_class="equity",
        market="NASDAQ",
        country="US",
        currency="USD",
        cik="0000320193",
        provider_symbols={"alpaca": "AAPL", "sec": "AAPL"},
        source="sec",
    )
    assert inst.instrument_id == "US:NASDAQ:AAPL"
    assert inst.isin is None


def test_instrument_rejects_bare_ticker_as_id() -> None:
    with pytest.raises(ValidationError, match="bare ticker"):
        Instrument(
            instrument_id="AAPL",
            symbol="AAPL",
            name="Apple Inc.",
            asset_class="equity",
            market="NASDAQ",
            country="US",
            currency="USD",
            source="sec",
        )


def test_instrument_rejects_unknown_extra_field() -> None:
    with pytest.raises(ValidationError):
        Instrument(
            instrument_id="US:NASDAQ:AAPL",
            symbol="AAPL",
            name="Apple Inc.",
            asset_class="equity",
            market="NASDAQ",
            country="US",
            currency="USD",
            source="sec",
            made_up_field="nope",
        )


# --- M00-T003: OHLCV bar ------------------------------------------------------


def _valid_bar_kwargs(**overrides: object) -> dict:
    base = dict(
        instrument_id="US:NASDAQ:AAPL",
        timeframe="1m",
        bar_start=datetime(2026, 9, 10, 13, 30, tzinfo=UTC),
        bar_end=datetime(2026, 9, 10, 13, 31, tzinfo=UTC),
        open=100.0,
        high=101.0,
        low=99.5,
        close=100.5,
        volume=1000.0,
        adjustment=AdjustmentMode.RAW,
        source="alpaca_iex",
        received_at=datetime(2026, 9, 10, 13, 31, 0, 250000, tzinfo=UTC),
    )
    base.update(overrides)
    return base


def test_ohlcv_bar_accepts_a_consistent_bar() -> None:
    bar = OHLCVBar(**_valid_bar_kwargs())
    assert bar.adjustment is AdjustmentMode.RAW


def test_ohlcv_bar_rejects_high_below_open() -> None:
    with pytest.raises(ValidationError, match="low <= open <= high"):
        OHLCVBar(**_valid_bar_kwargs(high=99.0, open=100.0))


def test_ohlcv_bar_rejects_negative_volume() -> None:
    with pytest.raises(ValidationError, match="volume"):
        OHLCVBar(**_valid_bar_kwargs(volume=-1.0))


def test_ohlcv_bar_rejects_non_positive_duration() -> None:
    with pytest.raises(ValidationError, match="bar_end"):
        OHLCVBar(**_valid_bar_kwargs(bar_end=_valid_bar_kwargs()["bar_start"]))


# --- M00-T004: Quote -----------------------------------------------------------


def _valid_quote_kwargs(**overrides: object) -> dict:
    base = dict(
        instrument_id="US:NASDAQ:AAPL",
        timestamp=datetime(2026, 9, 10, 13, 31, 0, 123000, tzinfo=UTC),
        bid=100.0,
        bid_size=200.0,
        ask=100.5,
        ask_size=150.0,
        source="alpaca_iex",
        received_at=datetime(2026, 9, 10, 13, 31, 0, 200000, tzinfo=UTC),
    )
    base.update(overrides)
    return base


def test_quote_accepts_a_normal_spread() -> None:
    quote = Quote(**_valid_quote_kwargs())
    assert quote.bid < quote.ask


def test_quote_rejects_crossed_market_by_default() -> None:
    with pytest.raises(ValidationError, match="crossed_market"):
        Quote(**_valid_quote_kwargs(bid=101.0, ask=100.0))


def test_quote_allows_crossed_market_when_explicitly_flagged() -> None:
    quote = Quote(**_valid_quote_kwargs(bid=101.0, ask=100.0, crossed_market=True))
    assert quote.crossed_market is True


# --- M00-T005: Filing ------------------------------------------------------------


def _valid_filing_kwargs(**overrides: object) -> dict:
    base = dict(
        filing_id="SEC:0000320193-26-000001",
        instrument_id="US:NASDAQ:AAPL",
        regulator="SEC",
        form_type="10-Q",
        period_end=date(2026, 6, 30),
        filed_at=datetime(2026, 8, 1, tzinfo=UTC),
        first_observed_at=datetime(2026, 8, 1, 0, 0, 1, tzinfo=UTC),
        accession_number="0000320193-26-000001",
        document_url="https://www.sec.gov/Archives/edgar/data/320193/example.htm",
        source="sec_edgar",
    )
    base.update(overrides)
    return base


def test_filing_accepts_observation_after_filing() -> None:
    filing = Filing(**_valid_filing_kwargs())
    assert filing.first_observed_at >= filing.filed_at


def test_filing_rejects_observation_before_filed_at() -> None:
    with pytest.raises(ValidationError, match="first_observed_at"):
        Filing(
            **_valid_filing_kwargs(
                first_observed_at=datetime(2026, 7, 31, tzinfo=UTC),
            )
        )


# --- M00-T006: Fundamental fact -----------------------------------------------


def test_fundamental_fact_accepts_a_normal_period() -> None:
    fact = FundamentalFact(
        instrument_id="US:NASDAQ:AAPL",
        taxonomy="us-gaap",
        concept="Revenues",
        unit="USD",
        value=1_000_000.0,
        period_start=date(2026, 4, 1),
        period_end=date(2026, 6, 30),
        filed_at=datetime(2026, 8, 1, tzinfo=UTC),
        form="10-Q",
        accession_number="0000320193-26-000001",
        source="sec_companyfacts",
    )
    assert fact.value == 1_000_000.0


def test_fundamental_fact_rejects_period_end_before_period_start() -> None:
    with pytest.raises(ValidationError, match="period_end"):
        FundamentalFact(
            instrument_id="US:NASDAQ:AAPL",
            taxonomy="us-gaap",
            concept="Revenues",
            unit="USD",
            value=1.0,
            period_start=date(2026, 6, 30),
            period_end=date(2026, 4, 1),
            filed_at=datetime(2026, 8, 1, tzinfo=UTC),
            form="10-Q",
            accession_number="0000320193-26-000001",
            source="sec_companyfacts",
        )


# --- M00-T007: Macro observation -----------------------------------------------


def test_macro_observation_allows_explicit_missing_value() -> None:
    obs = MacroObservation(
        series_id="CPIAUCSL",
        observation_date=date(2026, 8, 1),
        value=None,
        unit="Index",
        vintage_start=date(2026, 9, 1),
        vintage_end=date(9999, 12, 31),
        source="fred",
    )
    assert obs.value is None


def test_macro_observation_rejects_inverted_vintage_range() -> None:
    with pytest.raises(ValidationError, match="vintage_end"):
        MacroObservation(
            series_id="CPIAUCSL",
            observation_date=date(2026, 8, 1),
            value=1.0,
            unit="Index",
            vintage_start=date(2026, 9, 1),
            vintage_end=date(2026, 1, 1),
            source="fred",
        )


# --- M00-T008: News/event item --------------------------------------------------


def test_news_event_item_accepts_a_normal_article() -> None:
    item = NewsEventItem(
        event_id="abc123",
        headline="Apple reports quarterly results",
        publisher="Reuters",
        source_url="https://reuters.example/apple-results",
        first_seen_at=datetime(2026, 9, 10, tzinfo=UTC),
        ingested_at=datetime(2026, 9, 10, 0, 0, 5, tzinfo=UTC),
        language="en",
        affected_instruments=["US:NASDAQ:AAPL"],
        source="gdelt",
        trust_class=TrustClass.TIER_C_OPEN_AGGREGATOR,
    )
    assert item.trust_class is TrustClass.TIER_C_OPEN_AGGREGATOR


def test_news_event_item_rejects_empty_headline() -> None:
    with pytest.raises(ValidationError, match="headline"):
        NewsEventItem(
            event_id="abc123",
            headline="   ",
            publisher="Reuters",
            source_url="https://reuters.example/apple-results",
            first_seen_at=datetime(2026, 9, 10, tzinfo=UTC),
            ingested_at=datetime(2026, 9, 10, 0, 0, 5, tzinfo=UTC),
            language="en",
            source="gdelt",
            trust_class=TrustClass.TIER_C_OPEN_AGGREGATOR,
        )


# --- M00-T043: M0.14 Treasury yield point ---------------------------------------


def test_treasury_yield_point_accepts_a_normal_point() -> None:
    point = TreasuryYieldPoint(
        curve="US_TREASURY_PAR",
        date=date(2026, 9, 10),
        tenor="10Y",
        yield_pct=4.12,
        source="us_treasury",
    )
    assert point.tenor == "10Y"


@pytest.mark.parametrize("curve,tenor", [("", "10Y"), ("US_TREASURY_PAR", "")])
def test_treasury_yield_point_rejects_empty_curve_or_tenor(curve: str, tenor: str) -> None:
    with pytest.raises(ValidationError):
        TreasuryYieldPoint(
            curve=curve, date=date(2026, 9, 10), tenor=tenor, yield_pct=4.12, source="us_treasury"
        )
