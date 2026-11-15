from datetime import date

from trading_platform.data_sources.providers.fred.mapper import map_observation
from trading_platform.data_sources.providers.fred.models import FredRawObservation


def test_map_observation_produces_a_valid_canonical_macro_observation() -> None:
    raw = FredRawObservation(
        realtime_start=date(2026, 9, 10),
        realtime_end=date(9999, 12, 31),
        date=date(2026, 6, 1),
        value="314.121",
    )
    obs = map_observation(series_id="CPIAUCSL", raw=raw, unit="Index")
    assert obs.value == 314.121
    assert obs.vintage_start == date(2026, 9, 10)
    assert obs.vintage_end == date(9999, 12, 31)
    assert obs.source == "fred"


def test_map_observation_preserves_missing_value_as_none() -> None:
    raw = FredRawObservation(
        realtime_start=date(2026, 9, 10),
        realtime_end=date(9999, 12, 31),
        date=date(2026, 8, 1),
        value=".",
    )
    obs = map_observation(series_id="CPIAUCSL", raw=raw, unit="Index")
    assert obs.value is None
