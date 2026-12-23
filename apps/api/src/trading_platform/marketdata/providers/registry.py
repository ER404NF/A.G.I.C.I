"""Which providers have a concrete adapter in this build (M4.79, M4.91).

Two adapters ship: Coinbase Exchange public candles (history only, no credentials) and Alpaca
Basic (IEX) bars (history over REST, live over ``AlpacaWsTransport``; it needs the owner's keys).
Anything that needs to fetch history asks the registry, so a missing adapter, or an adapter whose
keys are not configured, is a clear, checkable state with a stated reason instead of a request
that fails somewhere deep inside a job. An adapter module registers a factory here when it
exists; tests register fakes.

Neither adapter has been run against its real service from this build: Coinbase was run once
(CLOSEOUT 04-02), Alpaca needs keys (OWNER-ACTIONS 2).
"""

from __future__ import annotations

from collections.abc import Callable

from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.providers.contracts import MarketDataProvider

AdapterFactory = Callable[[], MarketDataProvider]
SessionClassifier = Callable[[int], SessionKind]

ADAPTER_FACTORIES: dict[str, AdapterFactory] = {}  # additions and test fakes

ALPACA_CREDENTIALS = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")
TIINGO_CREDENTIALS = ("TIINGO_API_KEY",)


def _coinbase(session_classifier: SessionClassifier | None = None) -> MarketDataProvider:
    from trading_platform.marketdata.providers.coinbase_exchange import CoinbaseExchangeProvider

    return CoinbaseExchangeProvider()  # crypto has no sessions: nothing to classify


def _coinbase_reason() -> str | None:
    from trading_platform.data_sources.coinbase_gate import COINBASE_OFF, coinbase_allowed

    return None if coinbase_allowed() else COINBASE_OFF


def _alpaca_reason() -> str | None:
    from trading_platform.core.config import provider_credentials_present

    missing = [
        name
        for name, present in provider_credentials_present(ALPACA_CREDENTIALS).items()
        if not present
    ]
    if missing:
        return f"Alpaca keys are not configured ({', '.join(missing)} not set)"
    return None


def _alpaca(session_classifier: SessionClassifier | None = None) -> MarketDataProvider:
    from trading_platform.core.config import read_provider_credentials
    from trading_platform.marketdata.providers.alpaca_rest import AlpacaMarketDataProvider

    credentials = read_provider_credentials(ALPACA_CREDENTIALS)
    return AlpacaMarketDataProvider(
        credentials["ALPACA_API_KEY_ID"].get_secret_value(),
        credentials["ALPACA_API_SECRET_KEY"].get_secret_value(),
        session_classifier=session_classifier,
    )


# Adapters shipped in this build, kept apart from ADAPTER_FACTORIES so a test's fakes can still
# start from an empty registry. Every one takes the optional exchange-calendar classifier (the
# backfill job loads the stored sessions and hands it in; Coinbase ignores it).
BUILTIN_FACTORIES: dict[str, Callable[..., MarketDataProvider]] = {
    "coinbase_exchange": _coinbase,
    "alpaca": _alpaca,
}

# Why a built-in adapter cannot be built right now (None = it can): switched off, or no keys.
_BUILTIN_REASONS: dict[str, Callable[[], str | None]] = {
    "alpaca": _alpaca_reason,
    "coinbase_exchange": _coinbase_reason,
}


def registered_ids() -> list[str]:
    return sorted({*BUILTIN_FACTORIES, *ADAPTER_FACTORIES})


def unavailable_reason(provider_id: str) -> str | None:
    """None when an adapter can be built; otherwise a sentence saying why it cannot."""

    if provider_id in ADAPTER_FACTORIES:
        return None
    if provider_id not in BUILTIN_FACTORIES:
        return f"no adapter for {provider_id} exists in this build"
    check = _BUILTIN_REASONS.get(provider_id)
    return check() if check is not None else None


def has_adapter(provider_id: str) -> bool:
    return unavailable_reason(provider_id) is None


def build_adapter(
    provider_id: str, *, session_classifier: SessionClassifier | None = None
) -> MarketDataProvider | None:
    if unavailable_reason(provider_id) is not None:
        return None
    fake = ADAPTER_FACTORIES.get(provider_id)
    if fake is not None:
        return fake()
    return BUILTIN_FACTORIES[provider_id](session_classifier)
