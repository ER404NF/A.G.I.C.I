from pathlib import Path

import httpx

from trading_platform.data_sources.providers.treasury.client import TreasuryYieldCurveProvider
from trading_platform.data_sources.providers.treasury.rest import TreasuryRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "treasury"


def test_get_yield_curve_returns_canonical_points_for_every_row_and_tenor() -> None:
    csv_text = (FIXTURES / "yield_curve_2026.csv").read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        assert "type=daily_treasury_yield_curve" in str(request.url)
        return httpx.Response(200, text=csv_text)

    rest_client = TreasuryRestClient(transport=httpx.MockTransport(handler))
    with TreasuryYieldCurveProvider(rest_client=rest_client) as provider:
        points = provider.get_yield_curve(2026)

    assert len(points) == 2 * 14  # 2 rows x 14 mapped tenors
