"""Canonical, provider-neutral data contracts.

Source: spec/milestones/M00.md, section M0.6 (Canonical data contracts).

Every third-party provider response must be converted into one of these
schemas before it reaches feature code (spec/ARCHITECTURE.md, core boundary 2;
spec/milestones/M00.md M0.0). Provider-specific fields belong in adapter
metadata, not here (spec/CONTRACTS.md, Contract rule).
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, model_validator


class CanonicalModel(BaseModel):
    """Shared base for canonical contracts.

    ``extra="forbid"`` enforces spec/CONTRACTS.md's rule that a field must
    never be added merely because it is convenient: an unrecognized field
    fails loudly instead of being silently accepted.
    """

    model_config = ConfigDict(extra="forbid")


class TrustClass(StrEnum):
    """Provider trust classes (spec/milestones/M00.md M0.3)."""

    TIER_A_PRIMARY_OFFICIAL = "TIER_A_PRIMARY_OFFICIAL"
    TIER_B_LICENSED_VENDOR = "TIER_B_LICENSED_VENDOR"
    TIER_C_OPEN_AGGREGATOR = "TIER_C_OPEN_AGGREGATOR"
    TIER_D_UNOFFICIAL_RESEARCH = "TIER_D_UNOFFICIAL_RESEARCH"
    TIER_E_MANUAL_IMPORT = "TIER_E_MANUAL_IMPORT"


class AdjustmentMode(StrEnum):
    """Corporate-action adjustment modes (spec/milestones/M00.md M0.34)."""

    RAW = "RAW"
    SPLIT_ADJUSTED = "SPLIT_ADJUSTED"
    DIVIDEND_ADJUSTED = "DIVIDEND_ADJUSTED"
    TOTAL_RETURN_ADJUSTED = "TOTAL_RETURN_ADJUSTED"
    PROVIDER_ADJUSTED_UNKNOWN = "PROVIDER_ADJUSTED_UNKNOWN"


class Instrument(CanonicalModel):
    """M0.6.1 Instrument.

    ``instrument_id`` is the permanent primary key and must never be a bare
    ticker, because tickers change (M0.6.1).
    """

    instrument_id: str
    symbol: str
    name: str
    asset_class: str
    market: str
    country: str
    currency: str
    isin: str | None = None
    cik: str | None = None
    provider_symbols: dict[str, str] = {}
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    source: str

    @model_validator(mode="after")
    def _check_instrument_id_is_not_a_bare_ticker(self) -> Instrument:
        if self.instrument_id.strip() == "":
            raise ValueError("instrument_id must not be empty")
        if ":" not in self.instrument_id:
            raise ValueError(
                "instrument_id must not be a bare ticker; expected a "
                "composite key such as 'COUNTRY:MARKET:SYMBOL' (M0.6.1)"
            )
        if self.instrument_id == self.symbol:
            raise ValueError("instrument_id must not equal the bare symbol/ticker (M0.6.1)")
        if len(self.currency) != 3:
            raise ValueError("currency must be a 3-letter code")
        return self


class OHLCVBar(CanonicalModel):
    """M0.6.2 OHLCV bar, with M0.36 bar data-quality checks enforced."""

    instrument_id: str
    timeframe: str
    bar_start: datetime
    bar_end: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    trade_count: int | None = None
    vwap: float | None = None
    adjustment: AdjustmentMode
    source: str
    received_at: datetime

    @model_validator(mode="after")
    def _check_bar_quality(self) -> OHLCVBar:
        if self.bar_end <= self.bar_start:
            raise ValueError("bar_end must be strictly after bar_start")
        for field_name in ("open", "high", "low", "close"):
            if getattr(self, field_name) < 0:
                raise ValueError(f"{field_name} must not be negative (M0.36)")
        if not (self.low <= self.open <= self.high):
            raise ValueError("low <= open <= high must hold (M0.36)")
        if not (self.low <= self.close <= self.high):
            raise ValueError("low <= close <= high must hold (M0.36)")
        if self.volume < 0:
            raise ValueError("volume must be >= 0 (M0.36)")
        return self


class Quote(CanonicalModel):
    """M0.6.3 Quote, with M0.36 quote data-quality checks enforced.

    ``crossed_market`` makes the M0.36 exception explicit ("bid <= ask
    unless provider explicitly reports crossed market") instead of silently
    accepting a crossed quote as if it were ordinary.
    """

    instrument_id: str
    timestamp: datetime
    bid: float
    bid_size: float
    ask: float
    ask_size: float
    source: str
    received_at: datetime
    crossed_market: bool = False

    @model_validator(mode="after")
    def _check_quote_quality(self) -> Quote:
        if self.bid < 0 or self.ask < 0:
            raise ValueError("bid and ask must be >= 0 (M0.36)")
        if self.bid_size < 0 or self.ask_size < 0:
            raise ValueError("bid_size and ask_size must be >= 0")
        if self.bid > self.ask and not self.crossed_market:
            raise ValueError(
                "bid must be <= ask unless crossed_market=True is explicitly set (M0.36)"
            )
        return self


class Filing(CanonicalModel):
    """M0.6.4 Filing, with the M0.8.9 filing-time rule enforced."""

    filing_id: str
    instrument_id: str
    regulator: str
    form_type: str
    period_end: date
    filed_at: datetime
    first_observed_at: datetime
    accepted_at: datetime | None = None
    accession_number: str
    document_url: str
    source: str

    @model_validator(mode="after")
    def _check_filing_time_rule(self) -> Filing:
        if self.first_observed_at < self.filed_at:
            raise ValueError(
                "first_observed_at must not precede filed_at; a filing cannot be "
                "observed before its historical filing time (M0.8.9)"
            )
        if self.accepted_at is not None and self.first_observed_at < self.accepted_at:
            raise ValueError("first_observed_at must not precede accepted_at (M0.8.9)")
        return self


class FundamentalFact(CanonicalModel):
    """M0.6.5 Fundamental fact, with M0.36 fundamentals checks enforced."""

    instrument_id: str
    taxonomy: str
    concept: str
    unit: str
    value: float
    period_start: date
    period_end: date
    filed_at: datetime
    form: str
    accession_number: str
    source: str

    @model_validator(mode="after")
    def _check_period(self) -> FundamentalFact:
        if self.period_end < self.period_start:
            raise ValueError("period_end must not precede period_start")
        return self


class MacroObservation(CanonicalModel):
    """M0.6.6 Macro observation.

    ``value`` is optional because M0.36 requires missing macro values to be
    preserved explicitly rather than defaulted or dropped.
    """

    series_id: str
    observation_date: date
    value: float | None = None
    unit: str
    release_time: datetime | None = None
    vintage_start: date
    vintage_end: date
    source: str

    @model_validator(mode="after")
    def _check_vintage_range(self) -> MacroObservation:
        if self.vintage_end < self.vintage_start:
            raise ValueError("vintage_end must not precede vintage_start")
        return self


class NewsEventItem(CanonicalModel):
    """M0.6.7 News/event item, with M0.36 news checks enforced."""

    event_id: str
    headline: str
    publisher: str
    source_url: str
    published_at: datetime | None = None
    first_seen_at: datetime
    ingested_at: datetime
    language: str
    affected_instruments: list[str] = []
    source: str
    trust_class: TrustClass

    @model_validator(mode="after")
    def _check_news_quality(self) -> NewsEventItem:
        if self.headline.strip() == "":
            raise ValueError("headline must not be empty (M0.36)")
        if self.source_url.strip() == "":
            raise ValueError("source_url must not be empty (M0.36)")
        return self


class TreasuryYieldPoint(CanonicalModel):
    """M0.14 US Treasury par yield curve point.

    A distinct canonical contract (not `MacroObservation`) because M0.14
    defines its own schema explicitly, keyed by (curve, date, tenor)
    rather than a FRED/BLS-style series id.
    """

    curve: str
    date: date
    tenor: str
    yield_pct: float
    source: str

    @model_validator(mode="after")
    def _check_yield_point(self) -> TreasuryYieldPoint:
        if self.curve.strip() == "":
            raise ValueError("curve must not be empty")
        if self.tenor.strip() == "":
            raise ValueError("tenor must not be empty")
        return self
