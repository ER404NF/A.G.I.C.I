"""M0.22 Data availability classes — Türkiye zero-budget reality.

Source: spec/milestones/M00.md M0.22. This is the hardest market under
the $0 constraint; the architecture must explicitly distinguish these
four classes because they are not interchangeable — a page a human can
read is not the same guarantee as an authenticated API, which is not the
same as a purchasable historical dataset, which is not the same as an
unofficial research shim.
"""

from __future__ import annotations

from enum import StrEnum


class DataAvailabilityClass(StrEnum):
    PUBLIC_DISPLAY_DATA = "PUBLIC_DISPLAY_DATA"
    OFFICIAL_API_DATA = "OFFICIAL_API_DATA"
    HISTORICAL_DATASTORE_DATA = "HISTORICAL_DATASTORE_DATA"
    UNOFFICIAL_RESEARCH_FALLBACK = "UNOFFICIAL_RESEARCH_FALLBACK"
