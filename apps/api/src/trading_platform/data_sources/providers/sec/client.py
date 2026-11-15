"""SEC EDGAR provider adapter (M0.8.10 adapter files, composed).

Only this object should be held by other code; `submissions`,
`companyfacts`, `ticker_map`, etc. stay internal to
`data_sources.providers.sec` (spec/milestones/M01.md M1.3 Repository rule).
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from trading_platform.data_sources.cache import FileResponseCache
from trading_platform.data_sources.contracts import Filing, FundamentalFact
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.sec.companyfacts import (
    extract_concept_datapoints,
    fetch_companyfacts,
)
from trading_platform.data_sources.providers.sec.fair_access import SecHttpClient
from trading_platform.data_sources.providers.sec.mapper import map_filing, map_fundamental_fact
from trading_platform.data_sources.providers.sec.parser import filing_document_url
from trading_platform.data_sources.providers.sec.rss import (
    fetch_latest_filings,
    map_discovery_entry,
)
from trading_platform.data_sources.providers.sec.submissions import (
    Submissions,
    fetch_submissions,
    submissions_url,
)
from trading_platform.data_sources.providers.sec.ticker_map import (
    TickerMap,
    fetch_ticker_map,
    format_cik,
)


class SecEdgarProvider:
    def __init__(
        self,
        *,
        app_name: str,
        contact_email: str,
        http_client: SecHttpClient | None = None,
        transport: httpx.BaseTransport | None = None,
        cache: FileResponseCache | None = None,
    ) -> None:
        self._http = http_client or SecHttpClient(
            app_name=app_name, contact_email=contact_email, transport=transport, cache=cache
        )
        self._ticker_map: TickerMap | None = None

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> SecEdgarProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def cik_for_ticker(self, ticker: str) -> str:
        if self._ticker_map is None:
            self._ticker_map = fetch_ticker_map(self._http)
        return self._ticker_map.cik_for_ticker(ticker)

    def get_submissions(self, cik: int | str) -> Submissions:
        return fetch_submissions(self._http, cik)

    def get_filings(self, cik: int | str) -> list[Filing]:
        submissions = self.get_submissions(cik)
        observed_at = datetime.now(UTC)
        return [
            map_filing(cik=cik, filing=filing, observed_at=observed_at)
            for filing in submissions.recent_filings
        ]

    def discover_latest_filings(self, form_type: str, *, count: int = 40) -> list[Filing]:
        """M0.21: discovery only — resolve `get_filings(cik)` for the full record."""
        entries = fetch_latest_filings(self._http, form_type, count=count)
        observed_at = datetime.now(UTC)
        return [map_discovery_entry(entry, first_observed_at=observed_at) for entry in entries]

    def get_fundamental_facts(
        self, cik: int | str, *, taxonomy: str, concept: str
    ) -> list[FundamentalFact]:
        payload = fetch_companyfacts(self._http, cik)
        datapoints = extract_concept_datapoints(payload, taxonomy=taxonomy, concept=concept)
        return [
            map_fundamental_fact(cik=cik, taxonomy=taxonomy, concept=concept, datapoint=dp)
            for dp in datapoints
        ]

    def get_filing_document(
        self, cik: int | str, accession_number: str, primary_document: str
    ) -> tuple[str, bytes]:
        """M0.8.8: the raw filing document and the URL it came from (immutable, so cached)."""

        url = filing_document_url(cik, accession_number, primary_document)
        return url, self._http.get_bytes(url)

    def health(self, *, probe_cik: int | str = 320193) -> ProviderHealth:
        """M0.37: a minimal-cost probe — Apple's own submissions by default."""
        return self._http.probe(submissions_url(probe_cik))


__all__ = ["SecEdgarProvider", "format_cik"]
