from trading_platform.data_sources.availability import DataAvailabilityClass
from trading_platform.data_sources.providers.kap import AVAILABILITY, PUBLIC_SITE_URL


def test_kap_public_site_is_classified_as_display_only() -> None:
    assert PUBLIC_SITE_URL == "https://www.kap.org.tr/"
    assert AVAILABILITY is DataAvailabilityClass.PUBLIC_DISPLAY_DATA
