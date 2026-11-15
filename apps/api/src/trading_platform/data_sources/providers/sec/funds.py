"""M0.9 US funds and ETFs — free SEC datasets.

For price charts of listed ETFs, use Alpaca IEX exactly like ordinary
equities (M0.9). This module covers the regulatory/fundamental side that
is SEC-specific.

M0.9.2/M0.9.3: the Mutual Fund Prospectus Risk/Return and Form N-PORT
datasets are quarterly bulk ZIP downloads, hundreds of megabytes each;
ingestion is a background/batch job, not a request-time operation
(spec/milestones/M00.md M0.9.3) — same reasoning as `archives.py`. This
module only publishes the known-good URLs.
"""

from trading_platform.data_sources.providers.sec.fair_access import WWW_BASE_URL, SecHttpClient
from trading_platform.data_sources.providers.sec.ticker_map import TickerMap

#: M0.9.1 fund ticker mapping — same {"0": {"cik_str", "ticker", "title"}, ...}
#: shape as company_tickers.json; reuse `ticker_map.TickerMap.from_payload` to parse it.
FUND_TICKER_MAP_URL = f"{WWW_BASE_URL}/files/company_tickers_mf.json"

#: M0.9.2 quarterly ZIP datasets from mutual-fund prospectus risk/return summaries.
MUTUAL_FUND_PROSPECTUS_RISKRETURN_PAGE_URL = (
    f"{WWW_BASE_URL}/data-research/sec-markets-data/"
    "mutual-fund-prospectus-riskreturn-summary-data-sets"
)

#: M0.9.3 quarterly Form N-PORT datasets (monthly fund/ETF portfolio holdings), from Oct 2019.
FORM_N_PORT_DATASETS_PAGE_URL = (
    f"{WWW_BASE_URL}/data-research/sec-markets-data/form-n-port-data-sets"
)


def fetch_fund_ticker_map(http_client: SecHttpClient) -> TickerMap:
    return TickerMap.from_payload(http_client.get_json(FUND_TICKER_MAP_URL))
