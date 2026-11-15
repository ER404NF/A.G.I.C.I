"""ECB Data Portal adapter — daily euro foreign-exchange reference rates.

Source: spec/milestones/M00.md M0.15. These are daily reference rates,
not executable intraday market quotes (M0.15.1) — use for daily charts,
currency conversion, macro context, low-frequency backtests, and
valuation normalization; never to simulate one-minute FX execution.

API entry point (M0.15.2): https://data-api.ecb.europa.eu/service/
Example (M0.15.3): .../data/EXR/D.USD.EUR.SP00.A
Date range (M0.15.4): ?startPeriod=...&endPeriod=...
Multiple currencies (M0.15.5): D.USD+GBP+JPY.EUR.SP00.A

Reverification attempted 2026-09-13: the ECB Data Portal API returned
HTTP 503 on every attempt (both a live series query and the
documentation page). This implementation is therefore based on the
documented SDMX 2.1 JSON ("SDMX-JSON") response format, which the ECB
states its Data Portal API uses, rather than on a freshly confirmed live
example. **This should be spot-checked against a real live call before
being relied on for anything beyond local development/testing** — flagged
per AGENTS.md ("if blocked, stop and report the exact blocker") rather
than silently treated as fully verified.
"""
