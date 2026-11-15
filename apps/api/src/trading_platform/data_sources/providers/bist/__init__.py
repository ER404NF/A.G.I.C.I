"""Borsa İstanbul public data — reference/display only.

Source: spec/milestones/M00.md M0.23. Borsa İstanbul's public data page
displays market values with a **15-minute delay** (reverified live
2026-09-13 against `https://www.borsaistanbul.com/en/data` — the page
states "All data are 15 min delayed", confirmed).

Rules (M0.23):
- use public Borsa pages for reference and current manual downloads;
- do NOT assume complete historical BIST data is freely downloadable —
  Borsa İstanbul states historical datasets are sold through
  DataStore/historical data sales (`HISTORICAL_DATASTORE_DATA`, not
  zero-budget);
- do NOT build a high-frequency scraper against these public pages —
  this module intentionally contains no HTTP client;
- preserve a manual-import path for CSV files (see
  `providers/manual_import/`).

This module exists to hold the reference URLs and their
`DataAvailabilityClass`, not to fetch anything automatically.
"""

from trading_platform.data_sources.availability import DataAvailabilityClass

PUBLIC_DATA_PAGE_URL = "https://www.borsaistanbul.com/en/data"
EQUITY_MARKET_DATA_PAGE_URL = "https://www.borsaistanbul.com/en/data/equity-market-data"
DERIVATIVES_MARKET_DATA_PAGE_URL = "https://www.borsaistanbul.com/en/data/derivatives-market-data"

PUBLIC_DISPLAY_AVAILABILITY = DataAvailabilityClass.PUBLIC_DISPLAY_DATA
HISTORICAL_DATA_AVAILABILITY = DataAvailabilityClass.HISTORICAL_DATASTORE_DATA
PUBLIC_DATA_DELAY_MINUTES = 15
