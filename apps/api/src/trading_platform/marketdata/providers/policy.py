"""Source policy: which provider may serve which purpose in which deployment (M4.80, M4.81,
M4.97, M4.103).

Machine-enforced and deterministic. No model chooses a provider and no config typo can quietly
allow an execution price from a chart-grade source: M4 only implements chart / latest / research
/ backtest / reference purposes, so both execution purposes are denied for EVERY provider until
a later milestone adds stricter trade eligibility.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from trading_platform.marketdata.enums import MarketDataQuality


class MarketDataPurpose(StrEnum):
    CHART = "CHART"
    LATEST_UI = "LATEST_UI"
    RESEARCH = "RESEARCH"
    BACKTEST = "BACKTEST"
    PAPER_EXECUTION = "PAPER_EXECUTION"
    LIVE_EXECUTION = "LIVE_EXECUTION"
    REFERENCE_ANALYSIS = "REFERENCE_ANALYSIS"


class DeploymentMode(StrEnum):
    LOCAL_PERSONAL = "LOCAL_PERSONAL"
    PUBLIC = "PUBLIC"


EXECUTION_PURPOSES = frozenset(
    {MarketDataPurpose.PAPER_EXECUTION, MarketDataPurpose.LIVE_EXECUTION}
)


class PolicyDeniedError(Exception):
    def __init__(self, provider_id: str, purpose: MarketDataPurpose, reason: str) -> None:
        self.provider_id = provider_id
        self.purpose = purpose
        self.reason = reason
        super().__init__(f"{provider_id} may not serve {purpose.value}: {reason}")


@dataclass(frozen=True)
class ProviderRule:
    provider_id: str
    quality: MarketDataQuality
    allowed_purposes: frozenset[MarketDataPurpose]
    allowed_deployment_modes: frozenset[DeploymentMode]
    enabled: bool = True


_DISPLAY = frozenset(
    {
        MarketDataPurpose.CHART,
        MarketDataPurpose.LATEST_UI,
        MarketDataPurpose.RESEARCH,
        MarketDataPurpose.BACKTEST,
    }
)
_BOTH = frozenset(DeploymentMode)

DEFAULT_RULES: Mapping[str, ProviderRule] = {
    "alpaca": ProviderRule("alpaca", MarketDataQuality.FREE_EXCHANGE_LIMITED, _DISPLAY, _BOTH),
    # Tiingo's free plan is licensed for the account holder's own use, so never in PUBLIC mode
    "tiingo": ProviderRule(
        "tiingo",
        MarketDataQuality.FREE_EXCHANGE_LIMITED,
        # nothing that keeps a price or judges a model on it (its terms, 1.6 and 1.7)
        frozenset({MarketDataPurpose.CHART, MarketDataPurpose.LATEST_UI}),
        frozenset({DeploymentMode.LOCAL_PERSONAL}),
        enabled=False,  # adding the token is how a person turns it on (source_policy)
    ),
    # its terms do not cover an app given to other people: one setting turns it on for a checkout
    # run from source, and the installed app cannot (source_policy, data_sources/coinbase_gate.py)
    "coinbase_exchange": ProviderRule(
        "coinbase_exchange",
        MarketDataQuality.EXCHANGE_PUBLIC_LIVE,
        _DISPLAY,
        _BOTH,
        enabled=False,
    ),
    "yahoo_yfinance": ProviderRule(
        "yahoo_yfinance",
        MarketDataQuality.UNOFFICIAL_PERSONAL,
        frozenset({MarketDataPurpose.CHART, MarketDataPurpose.RESEARCH}),
        frozenset({DeploymentMode.LOCAL_PERSONAL}),
        enabled=False,  # off until a person turns it on for a personal install
    ),
    "borsa_istanbul_import": ProviderRule(
        "borsa_istanbul_import",
        MarketDataQuality.OFFICIAL_DELAYED_MANUAL,
        frozenset({MarketDataPurpose.CHART, MarketDataPurpose.RESEARCH}),
        _BOTH,
    ),
    "ecb": ProviderRule(
        "ecb",
        MarketDataQuality.OFFICIAL_REFERENCE,
        frozenset({MarketDataPurpose.REFERENCE_ANALYSIS, MarketDataPurpose.RESEARCH}),
        _BOTH,
    ),
    "us_treasury": ProviderRule(
        "us_treasury",
        MarketDataQuality.OFFICIAL_REFERENCE,
        frozenset({MarketDataPurpose.REFERENCE_ANALYSIS, MarketDataPurpose.RESEARCH}),
        _BOTH,
    ),
}


class SourcePolicy:
    def __init__(
        self,
        rules: Mapping[str, ProviderRule] | None = None,
        *,
        enabled_overrides: Mapping[str, bool] | None = None,
    ) -> None:
        self._rules = dict(rules or DEFAULT_RULES)
        self._enabled = dict(enabled_overrides or {})

    def rule(self, provider_id: str) -> ProviderRule | None:
        return self._rules.get(provider_id)

    def rules(self) -> list[ProviderRule]:
        return list(self._rules.values())

    def is_enabled(self, provider_id: str) -> bool:
        rule = self._rules.get(provider_id)
        return bool(self._enabled.get(provider_id, rule.enabled if rule else False))

    def assert_allowed(
        self, *, provider_id: str, purpose: MarketDataPurpose, deployment_mode: DeploymentMode
    ) -> ProviderRule:
        rule = self._rules.get(provider_id)
        if rule is None:
            raise PolicyDeniedError(provider_id, purpose, "provider has no policy rule")
        if purpose in EXECUTION_PURPOSES:
            raise PolicyDeniedError(
                provider_id, purpose, "execution pricing is not enabled by any M4 source"
            )
        if not self.is_enabled(provider_id):
            raise PolicyDeniedError(provider_id, purpose, "provider is disabled")
        if deployment_mode not in rule.allowed_deployment_modes:
            raise PolicyDeniedError(
                provider_id, purpose, f"not allowed in {deployment_mode.value} deployments"
            )
        if purpose not in rule.allowed_purposes:
            raise PolicyDeniedError(
                provider_id, purpose, f"{rule.quality.value} data may not serve this purpose"
            )
        return rule

    def allowed(
        self, *, provider_id: str, purpose: MarketDataPurpose, deployment_mode: DeploymentMode
    ) -> bool:
        try:
            self.assert_allowed(
                provider_id=provider_id, purpose=purpose, deployment_mode=deployment_mode
            )
        except PolicyDeniedError:
            return False
        return True


class PolicyConfigurationError(Exception):
    """The configuration itself is unsafe (M4.103)."""


def validate_startup(
    policy: SourcePolicy, deployment_mode: DeploymentMode, *, reviewed_override: bool = False
) -> list[str]:
    """A PUBLIC deployment with an unofficial, personal-use-only provider enabled is a
    configuration failure unless a reviewed override exists. Returns warnings otherwise."""

    warnings: list[str] = []
    for rule in policy.rules():
        if not policy.is_enabled(rule.provider_id):
            continue
        if deployment_mode not in rule.allowed_deployment_modes:
            if not reviewed_override:
                raise PolicyConfigurationError(
                    f"{rule.provider_id} is enabled but is not allowed in a "
                    f"{deployment_mode.value} deployment"
                )
            warnings.append(
                f"{rule.provider_id} enabled in {deployment_mode.value} under a reviewed override"
            )
    return warnings
