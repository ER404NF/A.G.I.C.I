import json
from datetime import date
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.ecb.client import EcbFxProvider
from trading_platform.data_sources.providers.ecb.rest import EcbRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "ecb"


def test_get_daily_fx_returns_canonical_observations_for_every_currency() -> None:
    payload = json.loads((FIXTURES / "multi_currency_sdmx.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        assert "D.USD+GBP.EUR.SP00.A" in str(request.url)
        return httpx.Response(200, json=payload)

    rest_client = EcbRestClient(transport=httpx.MockTransport(handler))
    with EcbFxProvider(rest_client=rest_client) as provider:
        observations = provider.get_daily_fx(["USD", "GBP"], retrieved_at=date(2026, 9, 13))

    assert len(observations) == 4
    series_ids = {o.series_id for o in observations}
    assert series_ids == {"ECB_FX_USD_EUR", "ECB_FX_GBP_EUR"}
