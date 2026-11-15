from datetime import date

import pytest

from trading_platform.data_sources.providers.bls.mapper import map_datapoint, period_to_date
from trading_platform.data_sources.providers.bls.models import BlsDatapoint


@pytest.mark.parametrize("period,expected_month", [("M01", 1), ("M07", 7), ("M12", 12)])
def test_period_to_date_handles_monthly_codes(period: str, expected_month: int) -> None:
    assert period_to_date("2026", period) == date(2026, expected_month, 1)


@pytest.mark.parametrize("period", ["M13", "Q01", "A01", "S01"])
def test_period_to_date_rejects_unsupported_codes(period: str) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        period_to_date("2026", period)


def test_map_datapoint_produces_a_valid_canonical_observation() -> None:
    dp = BlsDatapoint(year="2026", period="M07", periodName="July", value="314.540")
    obs = map_datapoint(
        series_id="CUUR0000SA0", datapoint=dp, unit="Index", ingested_at=date(2026, 9, 13)
    )
    assert obs.observation_date == date(2026, 7, 1)
    assert obs.value == 314.540
    assert obs.vintage_start == date(2026, 9, 13)
    assert obs.source == "bls"
