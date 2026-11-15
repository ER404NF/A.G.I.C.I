"""Source health (M9.38), derived from what the collector recorded, never from guesses.

The states, from the spec: HEALTHY, DEGRADED, STALE, RATE_LIMITED, AUTH_ERROR, PARSER_BROKEN,
DISABLED. The rules are written so that silence is not mistaken for sickness: "a quiet weekend feed
is not automatically broken". STALE means we have not managed to POLL the feed for a long time, not
that the feed has published nothing: a poll that came back "not modified" or with no new items is a
healthy poll.

Order of judgement (the first that applies wins):

1. DISABLED       the source is switched off
2. AUTH_ERROR     the last answer was a refusal (401/403)
3. RATE_LIMITED   the last answer was 429
4. PARSER_BROKEN  the last poll got an answer that could not be read
5. DEGRADED       the last poll failed some other way (it may still recover on its own)
6. STALE          no successful poll for several intervals (and none failing visibly)
7. HEALTHY
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

STALE_AFTER_INTERVALS = 3
MIN_STALE_AFTER = timedelta(hours=1)


class SourceHealth(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    RATE_LIMITED = "RATE_LIMITED"
    AUTH_ERROR = "AUTH_ERROR"
    PARSER_BROKEN = "PARSER_BROKEN"
    DISABLED = "DISABLED"


@dataclass(frozen=True)
class FeedState:
    """What the cursor and the latest run say about one feed."""

    enabled: bool
    poll_interval_seconds: int
    last_success_at: datetime | None
    last_attempt_at: datetime | None
    last_new_item_at: datetime | None
    consecutive_failures: int
    last_http_status: int | None
    last_outcome: str | None  # the latest run's outcome, if any
    circuit_open_until: datetime | None = None


@dataclass(frozen=True)
class HealthReport:
    state: SourceHealth
    reason: str


def evaluate_health(feed: FeedState, now: datetime) -> HealthReport:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not feed.enabled:
        return HealthReport(SourceHealth.DISABLED, "the source is switched off")
    if feed.consecutive_failures > 0:
        if feed.last_http_status in (401, 403):
            return HealthReport(
                SourceHealth.AUTH_ERROR, f"the source refused us (HTTP {feed.last_http_status})"
            )
        if feed.last_http_status == 429:
            return HealthReport(SourceHealth.RATE_LIMITED, "the source is rate limiting us")
        if feed.last_outcome == "PARSE_FAILED":
            return HealthReport(
                SourceHealth.PARSER_BROKEN, "the last answer could not be read as a feed"
            )
        return HealthReport(
            SourceHealth.DEGRADED,
            f"{feed.consecutive_failures} poll(s) in a row failed"
            + (f" (HTTP {feed.last_http_status})" if feed.last_http_status else ""),
        )
    if feed.last_success_at is None:
        return HealthReport(SourceHealth.STALE, "it has never been polled successfully")
    limit = max(
        timedelta(seconds=feed.poll_interval_seconds * STALE_AFTER_INTERVALS), MIN_STALE_AFTER
    )
    age = now - feed.last_success_at
    if age > limit:
        return HealthReport(
            SourceHealth.STALE,
            f"no successful poll for {int(age.total_seconds() // 60)} minutes",
        )
    return HealthReport(SourceHealth.HEALTHY, "polling normally")
