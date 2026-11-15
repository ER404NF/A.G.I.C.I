"""Every M0 REST adapter goes through the shared provider HTTP layer (M0.37-M0.40, M0.47).

The layer itself is tested in ``tests/unit/data_sources/test_http.py``. These tests prove each
adapter actually uses it: the provider id it records under, that a transient failure is retried,
that its ``health()`` is one request with no retry, and that no health error carries a credential.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.data_sources.providers.alpaca.rest import AlpacaRestClient
from trading_platform.data_sources.providers.bls.rate_limit import (
    BLS_DAILY_REQUEST_BUDGET,
    BLS_UNREGISTERED_DAILY_REQUEST_BUDGET,
)
from trading_platform.data_sources.providers.bls.rest import BlsRestClient
from trading_platform.data_sources.providers.coinbase.rest import CoinbaseRestClient
from trading_platform.data_sources.providers.ecb.rest import EcbRestClient
from trading_platform.data_sources.providers.fedrss.rest import FedRssClient
from trading_platform.data_sources.providers.frankfurter.rest import FrankfurterRestClient
from trading_platform.data_sources.providers.fred.rest import (
    FRED_SAFE_REQUESTS_PER_MINUTE,
    FredRestClient,
)
from trading_platform.data_sources.providers.gdelt.rest import GdeltRestClient
from trading_platform.data_sources.providers.sec.fair_access import SecHttpClient
from trading_platform.data_sources.providers.treasury.rest import TreasuryRestClient
from trading_platform.data_sources.rate_limit import QuotaExhausted

SECRET = "SECRET-API-KEY-1234"


BASE_URLS = {
    "fred": "https://api.stlouisfed.org/fred",
    "frankfurter": "https://api.frankfurter.dev/v2",
    "federal_reserve": "https://www.federalreserve.gov",
    "us_treasury": "https://home.treasury.gov",
    "coinbase": "https://api.coinbase.com/api/v3/brokerage",
    "alpaca_iex": "https://data.alpaca.markets",
}


def build(provider: str, handler: Callable[[httpx.Request], httpx.Response]):
    metrics = DataMetrics()
    slept: list[float] = []
    http = ProviderHttp(
        provider=provider,
        base_url=BASE_URLS.get(provider, ""),
        transport=httpx.MockTransport(handler),
        metrics=metrics,
        sleep=slept.append,
        jitter=lambda: 0.0,
    )
    return http, metrics, slept


# (provider id recorded, how to build the client around an injected layer)
FACTORIES: dict[str, tuple[str, Callable[[ProviderHttp], Any]]] = {
    "fred": ("fred", lambda http: FredRestClient(SECRET, http=http)),
    "ecb": ("ecb", lambda http: EcbRestClient(http=http)),
    "frankfurter": ("frankfurter", lambda http: FrankfurterRestClient(http=http)),
    "fedrss": ("federal_reserve", lambda http: FedRssClient(http=http)),
    "treasury": ("us_treasury", lambda http: TreasuryRestClient(http=http)),
    "gdelt": ("gdelt", lambda http: GdeltRestClient(http=http)),
    "coinbase": ("coinbase", lambda http: CoinbaseRestClient(http=http)),
    "alpaca": ("alpaca_iex", lambda http: AlpacaRestClient("id", SECRET, http=http)),
    "bls": ("bls", lambda http: BlsRestClient(http=http)),
}
IDS = list(FACTORIES)


@pytest.mark.parametrize("name", IDS)
def test_health_is_up_after_one_successful_request(name: str) -> None:
    provider, factory = FACTORIES[name]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    http, metrics, _ = build(provider, handler)
    result = factory(http).health()
    assert result.status == "UP" and result.error is None
    assert len(seen) == 1
    assert metrics.get("data_provider_requests_total", provider=provider, status="200") == 1


@pytest.mark.parametrize("name", IDS)
def test_a_failing_health_probe_is_one_request_not_five_and_is_down(name: str) -> None:
    provider, factory = FACTORIES[name]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(503)

    http, _, slept = build(provider, handler)
    result = factory(http).health()
    assert result.status == "DOWN" and result.error == "HTTP 503"
    assert len(seen) == 1 and slept == []


@pytest.mark.parametrize("name", IDS)
def test_a_health_error_never_carries_the_request_url_or_a_key(name: str) -> None:
    provider, factory = FACTORIES[name]

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    http, _, _ = build(provider, handler)
    result = factory(http).health()
    assert result.status == "DOWN" and result.error == "ConnectError"
    assert SECRET not in repr(result)


def _idle() -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, json={}))


@pytest.mark.parametrize("name", IDS)
def test_a_default_client_records_under_the_registry_provider_id(name: str) -> None:
    provider, _ = FACTORIES[name]
    default = {
        "fred": lambda: FredRestClient(SECRET, transport=_idle()),
        "ecb": lambda: EcbRestClient(transport=_idle()),
        "frankfurter": lambda: FrankfurterRestClient(transport=_idle()),
        "fedrss": lambda: FedRssClient(transport=_idle()),
        "treasury": lambda: TreasuryRestClient(transport=_idle()),
        "gdelt": lambda: GdeltRestClient(transport=_idle()),
        "coinbase": lambda: CoinbaseRestClient(transport=_idle()),
        "alpaca": lambda: AlpacaRestClient("id", SECRET, transport=_idle()),
        "bls": lambda: BlsRestClient(transport=_idle()),
    }[name]()
    try:
        assert default._client.provider == provider  # noqa: SLF001
    finally:
        default.close()


# ---- retry through the adapters' own calls ------------------------------------------------------


def test_fred_retries_a_transient_failure_and_keeps_the_key_out_of_metrics() -> None:
    answers = [httpx.Response(503), httpx.Response(200, json={"observations": []})]
    http, metrics, slept = build("fred", lambda request: answers.pop(0))
    from trading_platform.data_sources.providers.fred.rest import FredQueryMode

    client = FredRestClient(SECRET, http=http)
    assert client.get_series_observations("DGS10", mode=FredQueryMode.REVISED_RESEARCH) == []
    assert slept == [1.0]
    assert SECRET not in metrics.render_prometheus()


def test_fred_default_limiter_follows_the_documented_limit() -> None:
    client = FredRestClient(SECRET, transport=_idle())
    limiter = client._client.rate_limiter  # noqa: SLF001
    assert limiter is not None and FRED_SAFE_REQUESTS_PER_MINUTE == 100  # documented 120/min
    client.close()


def test_the_sec_client_retries_a_5xx_but_never_a_429_or_403() -> None:
    for code in (429, 403):
        seen: list[httpx.Request] = []

        def handler(
            request: httpx.Request, code: int = code, seen: list[httpx.Request] = seen
        ) -> httpx.Response:
            seen.append(request)
            return httpx.Response(code)

        client = SecHttpClient(
            app_name="App",
            contact_email="x@example.test",
            transport=httpx.MockTransport(handler),
            sleep=lambda s: None,
        )
        with pytest.raises(httpx.HTTPStatusError):
            client.get_json("https://data.sec.gov/submissions/CIK0000320193.json")
        assert len(seen) == 1  # M0.39: do not hammer SEC after a 403/429

    answers = [httpx.Response(503), httpx.Response(200, json={"ok": 1})]
    client = SecHttpClient(
        app_name="App",
        contact_email="x@example.test",
        transport=httpx.MockTransport(lambda request: answers.pop(0)),
        sleep=lambda s: None,
    )
    assert client.get_json("https://data.sec.gov/x") == {"ok": 1}


def test_the_sec_user_agent_is_sent_and_health_uses_it() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    client = SecHttpClient(
        app_name="App", contact_email="x@example.test", transport=httpx.MockTransport(handler)
    )
    assert client.probe("https://data.sec.gov/submissions/CIK0000320193.json").status == "UP"
    assert seen[0].headers["User-Agent"] == "App x@example.test"


# ---- BLS: the POST is a read, and the daily budget is enforced ----------------------------------


def _bls_ok() -> httpx.Response:
    return httpx.Response(
        200, json={"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": []}}
    )


def test_a_bls_timeseries_post_is_retried_because_it_only_reads() -> None:
    answers = [httpx.Response(503), _bls_ok()]
    http, _, slept = build("bls", lambda request: answers.pop(0))
    client = BlsRestClient(http=http)
    client.get_timeseries(["CUUR0000SA0"], start_year=2025, end_year=2026)
    assert slept == [1.0]


def test_bls_budgets_follow_registration() -> None:
    registered = BlsRestClient(registration_key="k", transport=_idle())
    unregistered = BlsRestClient(transport=_idle())
    assert registered._budget.remaining() == BLS_DAILY_REQUEST_BUDGET  # noqa: SLF001
    assert unregistered._budget.remaining() == BLS_UNREGISTERED_DAILY_REQUEST_BUDGET  # noqa: SLF001
    assert BLS_DAILY_REQUEST_BUDGET == 450 and BLS_UNREGISTERED_DAILY_REQUEST_BUDGET == 20
    registered.close()
    unregistered.close()


def test_bls_stops_asking_when_the_daily_budget_is_spent() -> None:
    from trading_platform.data_sources.rate_limit import DailyRequestBudget

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _bls_ok()

    client = BlsRestClient(
        transport=httpx.MockTransport(handler), daily_budget=DailyRequestBudget(2)
    )
    for _ in range(2):
        client.get_timeseries(["CUUR0000SA0"], start_year=2025, end_year=2026)
    with pytest.raises(QuotaExhausted) as raised:
        client.get_timeseries(["CUUR0000SA0"], start_year=2025, end_year=2026)
    assert len(seen) == 2 and raised.value.resets_at.hour == 0
    client.close()


def test_a_bls_health_probe_spends_one_query_and_is_not_retried() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(503)

    http, _, slept = build("bls", handler)
    result = BlsRestClient(http=http).health()
    assert result.status == "DOWN" and len(seen) == 1 and slept == []


def test_a_spent_bls_budget_reports_down_not_a_crash() -> None:
    from trading_platform.data_sources.rate_limit import DailyRequestBudget

    client = BlsRestClient(
        transport=httpx.MockTransport(lambda request: _bls_ok()), daily_budget=DailyRequestBudget(1)
    )
    client.get_timeseries(["CUUR0000SA0"], start_year=2025, end_year=2026)
    assert client.health().status == "DOWN"
    client.close()


# ---- the health probes use only documented parameters -------------------------------------------


def test_the_probe_requests_are_the_documented_cheap_ones() -> None:
    urls: dict[str, httpx.URL] = {}

    def recorder(provider: str) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            urls[provider] = request.url
            return httpx.Response(200, json={})

        return handler

    for name in ("fred", "ecb", "frankfurter", "fedrss", "treasury", "gdelt"):
        provider, factory = FACTORIES[name]
        http, _, _ = build(provider, recorder(name))
        factory(http).health()
    assert urls["fred"].params["limit"] == "1" and urls["fred"].params["sort_order"] == "desc"
    assert urls["ecb"].params["lastNObservations"] == "1"
    assert urls["frankfurter"].path == "/v2/rate/EUR/USD"
    assert urls["fedrss"].path == "/feeds/press_monetary.xml"
    assert urls["treasury"].path.endswith(
        ".csv/" + str(urls["treasury"].path.split("/")[-2]) + "/all"
    )
    assert urls["gdelt"].params["maxrecords"] == "1" and urls["gdelt"].params["timespan"] == "15min"
