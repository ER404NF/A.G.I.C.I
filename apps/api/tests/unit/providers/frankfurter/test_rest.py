import json
from datetime import date
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.frankfurter.rest import FrankfurterRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "frankfurter"


def _load(name: str) -> dict | list:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_get_all_rates_parses_the_flat_array_shape() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["base"] == "USD"
        return httpx.Response(200, json=_load("rates_base_usd.json"))

    client = FrankfurterRestClient(transport=httpx.MockTransport(handler))
    rates = client.get_all_rates(base="USD")

    assert len(rates) == 3
    eur = next(r for r in rates if r.quote == "EUR")
    assert eur.rate == 0.86075
    assert eur.date == date(2026, 9, 13)
    jpy = next(r for r in rates if r.quote == "JPY")
    assert jpy.date == date(2026, 9, 12)  # each currency keeps its own reporting date


def test_get_rate_parses_a_single_object() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/rate/USD/EUR"
        return httpx.Response(200, json=_load("rate_usd_eur.json"))

    client = FrankfurterRestClient(transport=httpx.MockTransport(handler))
    rate = client.get_rate("USD", "EUR")
    assert rate.rate == 0.86075


def test_get_rate_passes_date_param_when_given() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["date"] = request.url.params.get("date")
        return httpx.Response(200, json=_load("rate_usd_eur.json"))

    client = FrankfurterRestClient(transport=httpx.MockTransport(handler))
    client.get_rate("USD", "EUR", as_of=date(2026, 9, 1))
    assert seen["date"] == "2026-09-01"
