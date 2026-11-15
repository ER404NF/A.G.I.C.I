from datetime import date

from trading_platform.data_sources.providers.frankfurter.mapper import map_rate
from trading_platform.data_sources.providers.frankfurter.models import FrankfurterRate


def test_map_rate_labels_source_as_frankfurter_not_ecb() -> None:
    rate = FrankfurterRate(date=date(2026, 9, 13), base="USD", quote="EUR", rate=0.86075)
    obs = map_rate(rate, retrieved_at=date(2026, 9, 13))
    assert obs.source == "frankfurter"
    assert obs.series_id == "FRANKFURTER_FX_EUR_USD"
    assert obs.value == 0.86075
