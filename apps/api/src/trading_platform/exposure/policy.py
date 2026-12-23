"""The fixed public rules for what is downloaded and how it is read (ADR-0105).

Nothing here may depend on a holding: what this computer asks for must look the same whatever the
user owns.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Final

from trading_platform.core.geometry import Box

USER_AGENT: Final = "agici-research/0.1"

EPA: Final = "epa_ghgrp"
USGS: Final = "usgs_earthquakes"
NWS: Final = "nws_alerts"
NHC: Final = "nhc_storms"
SOURCES: Final = (EPA, USGS, NWS, NHC)

EVERY: Final[dict[str, timedelta]] = {
    EPA: timedelta(days=7),
    USGS: timedelta(minutes=10),
    NWS: timedelta(minutes=10),
    NHC: timedelta(minutes=30),
}
#: how soon a failed source is asked again, at the earliest
RETRY_AFTER: Final = timedelta(minutes=10)
#: a source that has not answered for this many of its intervals is called out of date
STALE_INTERVALS: Final = 3

#: Earthquakes: the USGS feed of magnitude 4.5 and above, inside these boxes (the 50 states, Puerto
#: Rico and neighbouring sea, then Guam and the Northern Marianas), where USGS made a ShakeMap.
REGIONS: Final = (Box(13.0, 72.0, -180.0, -60.0), Box(12.0, 21.0, 143.0, 147.0))
#: A ShakeMap whose strongest shaking anywhere is below this is not downloaded: light shaking, and
#: nothing the page shows by default.
SHAKEMAP_MIN_INTENSITY: Final = 4.0
#: The largest ShakeMap file accepted. Ridgecrest's largest is 73 MB.
MAX_DOWNLOAD_BYTES: Final = 96 * 1024 * 1024

DEFAULT_MIN_INTENSITY: Final = 4.0

#: A record saved within this time of being published counts as saved "at the time".
OBSERVED_LAG: Final = timedelta(hours=48)


def in_region(lat: float, lon: float) -> bool:
    return any(box.contains(lat, lon) for box in REGIONS)


def assumed_published(reporting_year: int) -> datetime:
    """EPA does not say when a year was first published. This assumption is stated on the page."""

    day = date(reporting_year + 1, 11, 1)
    return datetime(day.year, day.month, day.day, tzinfo=UTC)
