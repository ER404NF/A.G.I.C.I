from datetime import date

from trading_platform.data_sources.providers.ecb.mapper import map_row
from trading_platform.data_sources.providers.ecb.parser import EcbFxRow


def test_map_row_produces_a_valid_canonical_observation() -> None:
    row = EcbFxRow(currency="USD", observation_date=date(2026, 9, 9), value=1.0864)
    obs = map_row(row, retrieved_at=date(2026, 9, 13))
    assert obs.series_id == "ECB_FX_USD_EUR"
    assert obs.value == 1.0864
    assert obs.unit == "USD per EUR"
    assert obs.vintage_start == date(2026, 9, 13)
    assert obs.source == "ecb"
