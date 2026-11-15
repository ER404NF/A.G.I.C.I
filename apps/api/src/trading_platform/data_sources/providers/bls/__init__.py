"""BLS Public Data API adapter — direct US labor/inflation source.

Source: spec/milestones/M00.md M0.11. Use BLS when the system needs a
direct-source US labor/inflation series rather than FRED's aggregation.

Reverified 2026-09-13 against
https://www.bls.gov/developers/api_signature_v2.htm: the
`https://api.bls.gov/publicAPI/v2/timeseries/data/` endpoint and its
`seriesid`/`startyear`/`endyear`/`registrationkey` request fields still
match this milestone's research-time assumptions. The specific documented
quota numbers (unregistered: 25 daily queries/25 series/10 years;
registered v2: 500/50/20; rate 50 requests per 10 seconds) were not
independently reconfirmed on the fetched page and are carried forward
from the frozen research rather than treated as freshly verified.
"""
