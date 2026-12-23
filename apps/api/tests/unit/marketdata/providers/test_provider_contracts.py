"""Provider errors, retry, policy and resolver (M4.79-M4.81, M4.91-M4.99, M4.103, M4.110)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest

from trading_platform.instruments.enums import InstrumentType
from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.providers.contracts import (
    BarFetchRequest,
    BarFetchResult,
    LatestRequest,
    LatestResult,
    MarketDataProvider,
    ProviderEvent,
    ProviderHealth,
    ProviderMarketCapabilities,
    SubscriptionSet,
    assert_bar_request_supported,
)
from trading_platform.marketdata.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    category_for_http_status,
    error_from_exception,
    error_from_http,
    safe_message,
)
from trading_platform.marketdata.providers.policy import (
    DEFAULT_RULES,
    DeploymentMode,
    MarketDataPurpose,
    PolicyConfigurationError,
    PolicyDeniedError,
    SourcePolicy,
    validate_startup,
)
from trading_platform.marketdata.providers.resolver import (
    NO_CRYPTO,
    DataKind,
    InstrumentContext,
    MarketDataResolver,
    ResolverConfig,
)
from trading_platform.marketdata.providers.retry import retry_provider_call

Cat = ProviderErrorCategory


# -- errors -----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("status", "category", "retryable"),
    [
        (400, Cat.INVALID_REQUEST, False),
        (401, Cat.AUTH, False),
        (403, Cat.ENTITLEMENT, False),
        (404, Cat.NOT_FOUND, False),
        (422, Cat.INVALID_REQUEST, False),
        (429, Cat.RATE_LIMIT, True),
        (500, Cat.TRANSIENT, True),
        (503, Cat.TRANSIENT, True),
        (418, Cat.UNKNOWN, False),
    ],
)
def test_http_statuses_map_to_categories_and_retryability(
    status: int, category: Cat, retryable: bool
) -> None:
    assert category_for_http_status(status) is category
    error = error_from_http("alpaca", status, "x")
    assert error.retryable is retryable and error.http_status == status


def test_only_rate_limit_and_transient_are_retryable() -> None:
    for category in Cat:
        error = ProviderError("p", category, "x")
        assert error.retryable is (category in (Cat.RATE_LIMIT, Cat.TRANSIENT))


def test_messages_never_carry_secrets() -> None:
    raw = (
        "request failed: Authorization: Bearer abc123def456\n"
        "APCA-API-SECRET-KEY=supersecretvalue1234 token=zzz and "
        "0123456789abcdef0123456789abcdef0123 leaked"
    )
    message = safe_message(raw)
    for secret in (
        "abc123def456",
        "supersecretvalue1234",
        "zzz",
        "0123456789abcdef0123456789abcdef0123",
    ):
        assert secret not in message
    assert "\n" not in message and len(safe_message("word " * 200)) == 300
    error = ProviderError("alpaca", Cat.AUTH, raw, provider_request_id="req-1")
    assert "abc123def456" not in str(error) and error.provider_request_id == "req-1"


def test_timeouts_and_resets_are_transient_everything_else_unknown() -> None:
    assert error_from_exception("p", TimeoutError()).category is Cat.TRANSIENT
    assert error_from_exception("p", ConnectionResetError()).category is Cat.TRANSIENT
    assert error_from_exception("p", ValueError("boom")).category is Cat.UNKNOWN
    original = ProviderError("p", Cat.AUTH, "x")
    assert error_from_exception("p", original) is original


# -- retry ------------------------------------------------------------------------------------
class Flaky:
    def __init__(self, failures: list[Exception], result: str = "ok") -> None:
        self.failures = failures
        self.result = result
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return self.result


class Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


async def test_transient_errors_are_retried_with_exponential_backoff() -> None:
    call, sleeps = Flaky([error_from_http("p", 503), TimeoutError()]), Sleeps()
    assert await retry_provider_call("p", call, sleep=sleeps, base_delay_seconds=1) == "ok"
    assert call.calls == 3 and sleeps.delays == [1, 2]


async def test_a_429_waits_at_least_retry_after_but_never_beyond_the_cap() -> None:
    call, sleeps = Flaky([error_from_http("p", 429, retry_after_seconds=10)]), Sleeps()
    await retry_provider_call("p", call, sleep=sleeps, base_delay_seconds=1)
    assert sleeps.delays == [10]
    call, sleeps = Flaky([error_from_http("p", 429, retry_after_seconds=999)]), Sleeps()
    await retry_provider_call("p", call, sleep=sleeps, max_delay_seconds=30)
    assert sleeps.delays == [30]


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_client_errors_are_never_retried(status: int) -> None:
    call, sleeps = Flaky([error_from_http("p", status)]), Sleeps()
    with pytest.raises(ProviderError) as caught:
        await retry_provider_call("p", call, sleep=sleeps)
    assert call.calls == 1 and sleeps.delays == [] and not caught.value.retryable


async def test_retries_are_bounded_and_the_last_error_is_raised() -> None:
    call, sleeps = Flaky([error_from_http("p", 503)] * 10), Sleeps()
    with pytest.raises(ProviderError) as caught:
        await retry_provider_call("p", call, max_attempts=3, sleep=sleeps)
    assert call.calls == 3 and len(sleeps.delays) == 2 and caught.value.http_status == 503
    with pytest.raises(ValueError):
        await retry_provider_call("p", Flaky([]), max_attempts=0)


async def test_unknown_exceptions_surface_as_unknown_provider_errors_without_retry() -> None:
    call = Flaky([RuntimeError("boom")])
    with pytest.raises(ProviderError) as caught:
        await retry_provider_call("p", call, sleep=Sleeps())
    assert caught.value.category is Cat.UNKNOWN and call.calls == 1


# -- protocol ---------------------------------------------------------------------------------
CAPS = ProviderMarketCapabilities(
    historical_bar_timeframes=frozenset({60, 300}),
    realtime_channels=frozenset({"trades"}),
    latest_snapshot=True,
    trades=True,
    quotes=True,
    corporate_actions=False,
    reference_series=False,
    max_live_symbols=30,
    historical_lookback=None,
    quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
)


class FakeProvider:
    provider_id = "fake"
    capabilities = CAPS

    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
        return BarFetchResult(bars=[])

    async def fetch_latest(self, request: LatestRequest) -> LatestResult:
        return LatestResult()

    async def stream(self, subscriptions: SubscriptionSet) -> AsyncIterator[ProviderEvent]:
        yield ProviderEvent(control="subscribed")

    async def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True)


def test_a_conforming_adapter_satisfies_the_protocol_and_a_partial_one_does_not() -> None:
    assert isinstance(FakeProvider(), MarketDataProvider)

    class Partial:
        provider_id = "x"

    assert not isinstance(Partial(), MarketDataProvider)


def test_unsupported_requests_are_rejected_before_any_call() -> None:
    def request(timeframe: int, start: int = 1, end: int = 2) -> BarFetchRequest:
        return BarFetchRequest(uuid.uuid4(), "AAPL", timeframe, start, end)

    assert_bar_request_supported("fake", CAPS, request(60))
    for bad in (request(3600), request(60, 5, 5), request(60, 9, 1)):
        with pytest.raises(ProviderError) as caught:
            assert_bar_request_supported("fake", CAPS, bad)
        assert caught.value.category is Cat.INVALID_REQUEST and not caught.value.retryable


# -- policy -----------------------------------------------------------------------------------
P = MarketDataPurpose
D = DeploymentMode


def _policy(**enabled: bool) -> SourcePolicy:
    return SourcePolicy(enabled_overrides=enabled)


def test_the_specs_examples() -> None:
    yahoo_on = _policy(yahoo_yfinance=True)
    assert yahoo_on.allowed(
        provider_id="yahoo_yfinance", purpose=P.CHART, deployment_mode=D.LOCAL_PERSONAL
    )
    assert not yahoo_on.allowed(
        provider_id="yahoo_yfinance", purpose=P.CHART, deployment_mode=D.PUBLIC
    )
    assert not yahoo_on.allowed(
        provider_id="yahoo_yfinance", purpose=P.LIVE_EXECUTION, deployment_mode=D.LOCAL_PERSONAL
    )
    assert not _policy().allowed(
        provider_id="ecb", purpose=P.LIVE_EXECUTION, deployment_mode=D.LOCAL_PERSONAL
    )
    assert _policy().allowed(
        provider_id="alpaca", purpose=P.CHART, deployment_mode=D.LOCAL_PERSONAL
    )


def test_yahoo_is_disabled_by_default_and_execution_is_denied_for_every_provider() -> None:
    assert not _policy().allowed(
        provider_id="yahoo_yfinance", purpose=P.CHART, deployment_mode=D.LOCAL_PERSONAL
    )
    for provider_id in DEFAULT_RULES:
        for purpose in (P.LIVE_EXECUTION, P.PAPER_EXECUTION):
            with pytest.raises(PolicyDeniedError):
                _policy(yahoo_yfinance=True).assert_allowed(
                    provider_id=provider_id, purpose=purpose, deployment_mode=D.LOCAL_PERSONAL
                )


def test_official_reference_data_cannot_serve_price_purposes_and_unknown_providers_are_denied() -> (
    None
):
    for purpose in (P.LATEST_UI, P.CHART, P.BACKTEST):
        assert not _policy().allowed(
            provider_id="us_treasury", purpose=purpose, deployment_mode=D.PUBLIC
        )
    assert _policy().allowed(
        provider_id="us_treasury", purpose=P.REFERENCE_ANALYSIS, deployment_mode=D.PUBLIC
    )
    with pytest.raises(PolicyDeniedError, match="no policy rule"):
        _policy().assert_allowed(provider_id="mystery", purpose=P.CHART, deployment_mode=D.PUBLIC)


def test_a_public_deployment_with_a_personal_only_provider_fails_at_startup() -> None:
    assert validate_startup(_policy(), D.PUBLIC) == []
    assert validate_startup(_policy(yahoo_yfinance=True), D.LOCAL_PERSONAL) == []
    with pytest.raises(PolicyConfigurationError, match="yahoo_yfinance"):
        validate_startup(_policy(yahoo_yfinance=True), D.PUBLIC)
    warnings = validate_startup(_policy(yahoo_yfinance=True), D.PUBLIC, reviewed_override=True)
    assert "reviewed override" in warnings[0]


# -- resolver ---------------------------------------------------------------------------------
def _resolve(
    instrument: InstrumentContext,
    *,
    kind: DataKind = DataKind.BARS,
    purpose: P = P.CHART,
    mode: D = D.LOCAL_PERSONAL,
    config: ResolverConfig | None = None,
    **enabled: bool,
):  # type: ignore[no-untyped-def]
    resolver = MarketDataResolver(_policy(**enabled), config)
    return resolver.resolve(instrument, data_kind=kind, purpose=purpose, deployment_mode=mode)


US = InstrumentContext(InstrumentType.EQUITY_COMMON, "XNAS", "US")
BIST = InstrumentContext(InstrumentType.EQUITY_COMMON, "XIST", "TR")


def test_us_equities_use_alpaca_iex_only_when_configured() -> None:
    decision = _resolve(US, config=ResolverConfig(alpaca_configured=True))
    assert (decision.available, decision.provider_id, decision.feed_id) == (True, "alpaca", "iex")
    assert (
        decision.quality is MarketDataQuality.FREE_EXCHANGE_LIMITED and not decision.quality_changed
    )
    unavailable = _resolve(US)
    assert not unavailable.available and unavailable.requested_provider == "alpaca"
    assert "not configured" in unavailable.reason


def test_bist_prefers_official_coverage_then_falls_back_visibly_and_only_locally() -> None:
    official = _resolve(BIST, config=ResolverConfig(official_bist_coverage=True))
    assert official.provider_id == "borsa_istanbul_import" and not official.quality_changed

    fallback = _resolve(BIST, yahoo_yfinance=True)
    assert fallback.available and fallback.provider_id == "yahoo_yfinance"
    assert fallback.requested_provider == "borsa_istanbul_import"  # what was asked for
    assert fallback.quality_changed and fallback.fallback_reason
    assert fallback.quality is MarketDataQuality.UNOFFICIAL_PERSONAL  # never labeled official

    assert not _resolve(BIST).available  # yfinance disabled by default
    assert not _resolve(BIST, mode=D.PUBLIC, yahoo_yfinance=True).available
    assert not _resolve(BIST, purpose=P.LATEST_UI, yahoo_yfinance=True).available


def test_a_us_provider_outage_is_never_papered_over_with_yahoo() -> None:
    unavailable = _resolve(US, yahoo_yfinance=True)  # alpaca not configured
    assert not unavailable.available and unavailable.provider_id is None


def test_crypto_fx_and_treasuries_use_their_own_paths() -> None:
    pair = InstrumentContext(InstrumentType.CRYPTO_SPOT_PAIR)
    off = _resolve(pair)  # as shipped: its terms do not cover this app
    assert not off.available and off.reason == NO_CRYPTO
    crypto = _resolve(pair, coinbase_exchange=True)
    assert crypto.provider_id == "coinbase_exchange"
    fx = InstrumentContext(InstrumentType.FX_REFERENCE_PAIR)
    assert not _resolve(fx).available  # no market bars for a reference pair
    ecb = _resolve(fx, kind=DataKind.REFERENCE, purpose=P.REFERENCE_ANALYSIS)
    assert ecb.provider_id == "ecb" and ecb.quality is MarketDataQuality.OFFICIAL_REFERENCE
    note = InstrumentContext(InstrumentType.TREASURY_NOTE)
    assert not _resolve(note).available
    assert (
        _resolve(note, kind=DataKind.REFERENCE, purpose=P.REFERENCE_ANALYSIS).provider_id
        == "us_treasury"
    )
    assert not _resolve(
        fx, kind=DataKind.REFERENCE, purpose=P.CHART
    ).available  # reference is not a price


def test_execution_purposes_and_unknown_types_are_unavailable() -> None:
    config = ResolverConfig(alpaca_configured=True)
    for purpose in (P.LIVE_EXECUTION, P.PAPER_EXECUTION):
        decision = _resolve(US, purpose=purpose, config=config)
        assert not decision.available and "execution" in decision.reason
    assert not _resolve(InstrumentContext(InstrumentType.OPTION, "XNAS")).available
