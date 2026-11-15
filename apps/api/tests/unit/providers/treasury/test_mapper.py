from datetime import date

from trading_platform.data_sources.providers.treasury.mapper import map_row
from trading_platform.data_sources.providers.treasury.parser import TreasuryCsvRow


def test_map_row_produces_one_point_per_tenor() -> None:
    row = TreasuryCsvRow(row_date=date(2026, 9, 9), yields_by_tenor={"10Y": 4.12, "30Y": 4.38})
    points = map_row(row)
    assert len(points) == 2
    by_tenor = {p.tenor: p for p in points}
    assert by_tenor["10Y"].yield_pct == 4.12
    assert by_tenor["10Y"].curve == "US_TREASURY_PAR"
    assert by_tenor["10Y"].source == "us_treasury"
