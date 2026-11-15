"""KAP (Kamuyu Aydınlatma Platformu) public website — Turkish disclosures.

Source: spec/milestones/M00.md M0.24. Reverified live 2026-09-13 against
`https://www.kap.org.tr/` — confirms a working public disclosure/notification
search, corporate action calendar, and financial report downloads.

Rules (M0.24):
- use KAP public pages manually or low-volume where appropriate;
- store the original disclosure URL and record publication time;
- download user-selected attachments when needed, not proactively;
- avoid high-intensity crawling — KAP's own API integration document
  says high-density requests should go through the formal API (see
  `providers/mkk/` for the MKK-operated API path) after required
  procedures are completed.

This module holds the reference URL and classification only; no scraper.
"""

from trading_platform.data_sources.availability import DataAvailabilityClass

PUBLIC_SITE_URL = "https://www.kap.org.tr/"
AVAILABILITY = DataAvailabilityClass.PUBLIC_DISPLAY_DATA
