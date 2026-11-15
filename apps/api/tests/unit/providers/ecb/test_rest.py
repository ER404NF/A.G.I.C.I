from datetime import date

from trading_platform.data_sources.providers.ecb.rest import daily_fx_url


def test_daily_fx_url_single_currency_matches_m0153_example() -> None:
    assert daily_fx_url(["USD"]) == (
        "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?format=jsondata"
    )


def test_daily_fx_url_multiple_currencies_matches_m0155_example() -> None:
    url = daily_fx_url(["USD", "GBP", "JPY"])
    assert "D.USD+GBP+JPY.EUR.SP00.A" in url


def test_daily_fx_url_includes_date_range() -> None:
    url = daily_fx_url(["USD"], start_period=date(2026, 1, 1), end_period=date(2026, 9, 10))
    assert "startPeriod=2026-01-01" in url
    assert "endPeriod=2026-09-10" in url
