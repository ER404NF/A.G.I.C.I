from trading_platform.data_sources.availability import DataAvailabilityClass
from trading_platform.data_sources.providers.bist import (
    HISTORICAL_DATA_AVAILABILITY,
    PUBLIC_DATA_DELAY_MINUTES,
    PUBLIC_DATA_PAGE_URL,
    PUBLIC_DISPLAY_AVAILABILITY,
)


def test_public_data_is_delayed_and_classified_as_display_only() -> None:
    assert PUBLIC_DATA_DELAY_MINUTES == 15
    assert PUBLIC_DISPLAY_AVAILABILITY is DataAvailabilityClass.PUBLIC_DISPLAY_DATA
    assert PUBLIC_DATA_PAGE_URL.startswith("https://www.borsaistanbul.com/")


def test_historical_data_is_classified_as_datastore_not_zero_budget() -> None:
    assert HISTORICAL_DATA_AVAILABILITY is DataAvailabilityClass.HISTORICAL_DATASTORE_DATA
