"""
yfinance — unofficial Turkish (and general) historical-price fallback.

Source: spec/milestones/M00.md M0.27. MUST be treated as `TIER_D_UNOFFICIAL_RESEARCH` /
`UNOFFICIAL_RESEARCH_FALLBACK`: yfinance is not affiliated with or endorsed by Yahoo, its own docs
say it is for research/educational use and personal use only, endpoints may change, and adjustment
behavior can differ from official exchange files. Never the sole source for a live automated
execution decision without cross-checking current broker/exchange data (M0.27).

Update 2026-11-03: the live shim exists (``live.py``). ``yfinance`` is an OPTIONAL dependency (the
``research-fallback`` extra: ``uv sync --extra research-fallback``), imported only when a download
is made; the provider refuses to be built unless ``enabled=True`` is passed on purpose. The mapper
still works on plain rows, so it is testable without pandas. Live-checked once on 2026-11-03
(THYAO.IS, 14 daily bars, health UP in about 7 seconds); Yahoo's prices carry float32 noise
(242.1999969...), which is kept as received and is one more reason this tier is research only.
"""

from trading_platform.data_sources.availability import DataAvailabilityClass
from trading_platform.data_sources.contracts import TrustClass

AVAILABILITY = DataAvailabilityClass.UNOFFICIAL_RESEARCH_FALLBACK
TRUST_CLASS = TrustClass.TIER_D_UNOFFICIAL_RESEARCH
SOURCE = "yfinance_research"

#: M0.27 example: BIST tickers are commonly represented with a `.IS` suffix.
BIST_TICKER_SUFFIX = ".IS"
