"""Deterministic provider resolver (M4.79, M4.80, M4.109, M4.110).

Answers "which source serves this instrument for this purpose?" without any model in the loop.
A decision names the requested and the actual provider; if they differ it says why and whether
the quality changed, so a fallback can never be mistaken for the requested source (no silently
substituting Yahoo while still labeling IEX).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from trading_platform.instruments.enums import InstrumentType
from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.providers.policy import (
    DeploymentMode,
    MarketDataPurpose,
    PolicyDeniedError,
    SourcePolicy,
)


class DataKind(StrEnum):
    BARS = "BARS"
    LATEST = "LATEST"
    REFERENCE = "REFERENCE"


@dataclass(frozen=True)
class InstrumentContext:
    instrument_type: InstrumentType
    market_mic: str | None = None
    country_code: str | None = None


@dataclass(frozen=True)
class ResolverConfig:
    alpaca_configured: bool = False
    tiingo_configured: bool = False
    official_bist_coverage: bool = False  # exact imported-bulletin coverage for this instrument


@dataclass(frozen=True)
class MarketDataSourceDecision:
    available: bool
    provider_id: str | None
    feed_id: str | None
    quality: MarketDataQuality | None
    reason: str
    requested_provider: str | None = None
    fallback_reason: str | None = None
    quality_changed: bool = False

    @property
    def actual_provider(self) -> str | None:
        return self.provider_id


_US_EQUITY_LIKE = frozenset(
    {
        InstrumentType.EQUITY_COMMON,
        InstrumentType.EQUITY_PREFERRED,
        InstrumentType.ETF,
        InstrumentType.ETN,
        InstrumentType.ADR,
        InstrumentType.CLOSED_END_FUND,
        InstrumentType.UNIT,
    }
)
US_MICS = frozenset({"XNAS", "XNYS", "XASE", "ARCX", "BATS", "IEXG"})
_TREASURY = frozenset(
    {
        InstrumentType.TREASURY_BILL,
        InstrumentType.TREASURY_NOTE,
        InstrumentType.TREASURY_BOND,
        InstrumentType.TREASURY_TIPS,
        InstrumentType.TREASURY_FRN,
    }
)
BIST_MIC = "XIST"
NO_STOCKS = "there is no US stock price source in this version"
NO_CRYPTO = "there is no crypto price source in this version"


def _none(reason: str, requested: str | None = None) -> MarketDataSourceDecision:
    return MarketDataSourceDecision(False, None, None, None, reason, requested_provider=requested)


class MarketDataResolver:
    def __init__(self, policy: SourcePolicy, config: ResolverConfig | None = None) -> None:
        self._policy = policy
        self._config = config or ResolverConfig()

    def resolve(
        self,
        instrument: InstrumentContext,
        *,
        data_kind: DataKind,
        purpose: MarketDataPurpose,
        deployment_mode: DeploymentMode,
        official_bist_coverage: bool | None = None,
    ) -> MarketDataSourceDecision:
        """``official_bist_coverage`` says whether THIS instrument has imported Borsa Istanbul data
        (the query service knows; None keeps the resolver's configured default)."""

        kind = instrument.instrument_type
        if kind in _US_EQUITY_LIKE and instrument.market_mic in US_MICS:
            if not self._policy.is_enabled("alpaca"):
                return _none(NO_STOCKS)
            return self._pick(
                "alpaca",
                "iex",
                self._config.alpaca_configured,
                "Alpaca is not configured",
                purpose,
                deployment_mode,
            )
        if kind in _US_EQUITY_LIKE and instrument.market_mic == BIST_MIC:
            covered = (
                self._config.official_bist_coverage
                if official_bist_coverage is None
                else official_bist_coverage
            )
            return self._bist(purpose, deployment_mode, covered)
        if kind is InstrumentType.CRYPTO_SPOT_PAIR:
            if not self._policy.is_enabled("coinbase_exchange"):
                return _none(NO_CRYPTO)
            return self._pick(
                "coinbase_exchange", "public_rest", True, "", purpose, deployment_mode
            )
        if kind is InstrumentType.FX_SPOT_PAIR:
            return self._pick(
                "tiingo",
                "fx",
                self._config.tiingo_configured,
                "Tiingo is not configured",
                purpose,
                deployment_mode,
            )
        if kind is InstrumentType.FX_REFERENCE_PAIR:
            if data_kind is not DataKind.REFERENCE:
                return _none("FX reference pairs have reference rates, not market bars", "ecb")
            return self._pick("ecb", None, True, "", purpose, deployment_mode)
        if kind in _TREASURY:
            if data_kind is not DataKind.REFERENCE:
                return _none(
                    "Treasury securities have reference rates here, not price series",
                    "us_treasury",
                )
            return self._pick("us_treasury", None, True, "", purpose, deployment_mode)
        return _none(f"no zero-budget source is defined for {kind.value}")

    def _pick(
        self,
        provider_id: str,
        feed_id: str | None,
        configured: bool,
        unavailable_reason: str,
        purpose: MarketDataPurpose,
        deployment_mode: DeploymentMode,
    ) -> MarketDataSourceDecision:
        if not configured:
            return _none(unavailable_reason, provider_id)
        try:
            rule = self._policy.assert_allowed(
                provider_id=provider_id, purpose=purpose, deployment_mode=deployment_mode
            )
        except PolicyDeniedError as exc:
            return _none(exc.reason, provider_id)
        return MarketDataSourceDecision(
            True,
            provider_id,
            feed_id,
            rule.quality,
            "primary source",
            requested_provider=provider_id,
        )

    def _bist(
        self, purpose: MarketDataPurpose, deployment_mode: DeploymentMode, covered: bool
    ) -> MarketDataSourceDecision:
        official = "borsa_istanbul_import"
        if covered:
            primary = self._pick(official, None, True, "", purpose, deployment_mode)
            if primary.available:
                return primary
        fallback = self._pick("yahoo_yfinance", None, True, "", purpose, deployment_mode)
        if not fallback.available:
            return _none(
                "no official BIST coverage and the unofficial fallback is not allowed", official
            )
        return MarketDataSourceDecision(
            True,
            "yahoo_yfinance",
            None,
            fallback.quality,
            "unofficial personal-use fallback",
            requested_provider=official,
            fallback_reason="no exact official BIST bulletin coverage for this instrument",
            quality_changed=True,
        )
