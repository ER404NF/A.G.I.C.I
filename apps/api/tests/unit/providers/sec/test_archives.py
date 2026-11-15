from trading_platform.data_sources.providers.sec.archives import (
    COMPANY_FACTS_ARCHIVE_URL,
    SUBMISSIONS_ARCHIVE_URL,
)


def test_archive_urls_point_at_sec_gov() -> None:
    assert COMPANY_FACTS_ARCHIVE_URL.startswith("https://www.sec.gov/")
    assert SUBMISSIONS_ARCHIVE_URL.startswith("https://www.sec.gov/")
    assert COMPANY_FACTS_ARCHIVE_URL.endswith(".zip")
    assert SUBMISSIONS_ARCHIVE_URL.endswith(".zip")
