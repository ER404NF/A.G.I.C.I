"""M0.8.3 Ticker/CIK mapping.

Source: `https://www.sec.gov/files/company_tickers.json` (refresh
daily/weekly, cache locally). A bare ticker must never be used as a
permanent instrument key (spec/milestones/M00.md M0.6.1) — this module
only resolves ticker -> CIK, it does not mint instrument identity itself.
"""

from __future__ import annotations

from trading_platform.data_sources.providers.sec.fair_access import SecHttpClient

TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"


def format_cik(cik: int | str) -> str:
    """M0.8.4: CIK must be 10 digits with leading zeros."""
    cik_str = str(cik).strip()
    if not cik_str.isdigit():
        raise ValueError(f"cik must be numeric, got {cik!r}")
    if len(cik_str) > 10:
        raise ValueError(f"cik has more than 10 digits: {cik!r}")
    return cik_str.zfill(10)


class TickerMap:
    """An immutable snapshot of the SEC ticker -> CIK/name mapping."""

    def __init__(self, entries: dict[str, dict]) -> None:
        self._by_ticker: dict[str, dict] = {}
        for entry in entries.values():
            ticker = entry["ticker"].upper()
            self._by_ticker[ticker] = {
                "cik": format_cik(entry["cik_str"]),
                "title": entry["title"],
            }

    @classmethod
    def from_payload(cls, payload: dict) -> TickerMap:
        """Parse the raw `company_tickers.json` shape: {"0": {...}, "1": {...}, ...}."""
        return cls(payload)

    def __len__(self) -> int:
        return len(self._by_ticker)

    def cik_for_ticker(self, ticker: str) -> str:
        try:
            return self._by_ticker[ticker.upper()]["cik"]
        except KeyError:
            raise KeyError(f"unknown ticker: {ticker!r}") from None

    def name_for_ticker(self, ticker: str) -> str:
        try:
            return self._by_ticker[ticker.upper()]["title"]
        except KeyError:
            raise KeyError(f"unknown ticker: {ticker!r}") from None


def fetch_ticker_map(http_client: SecHttpClient) -> TickerMap:
    return TickerMap.from_payload(http_client.get_json(TICKER_MAP_URL))


__all__ = ["TICKER_MAP_URL", "TickerMap", "fetch_ticker_map", "format_cik"]
