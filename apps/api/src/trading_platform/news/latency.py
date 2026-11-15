"""Latency telemetry (M9.39): how long after a publisher published did this system first see it?

M9.39 names four legs: publisher publish to first observed, first observed to persisted,
persisted to WebSocket, WebSocket to UI render. Two can be measured from what is stored, and
are here:

* ``publish → first observed``: the publisher's own claimed time against the moment the collector
  first saw the item. This is the feed's latency plus our polling interval, and it is OUTSIDE this
  application's control (M9.39 says so); it is shown so a reader knows how late "real time" is.
  Only a publisher time with a known zone counts (an explicit offset or the source's declared zone);
  an item the publisher stamped in the future (its clock is ahead, or a scheduled time) is counted
  apart and never averaged in as a negative latency.
* ``first observed → persisted``: when the collector saw it against when the database row was
  written (the initial local target is p95 under two seconds, an inference in the spec).

The third leg, persisted to WebSocket, exists only inside the running API (a socket exists nowhere
else): ``live_events.LiveStats`` records it there and ``GET /news/latency`` reports it. The fourth,
WebSocket to the screen, is the browser's own clock and nothing reports it to the server. A leg that
is not measured is listed as unmeasured instead of being reported as zero.

Items made by the filing bridge are first seen when M8 first saw the filing, not when the bridge
ran, so they have no ``observe → persist`` leg and are left out of it.

A feed's first successful read returns what the publisher had already published, sometimes weeks
before this system existed. That is a backlog, not a delay, so the items first seen in a feed's
first successful read are counted (``backlog``) and left out of the publisher-to-first-seen leg; a
fresh install would otherwise report the age of the feed's history as its latency.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.news.derived import DERIVED_SOURCES

# the spec's initial local target for the observe → persist leg (an inference, not a requirement)
OBSERVE_TO_PERSIST_P95_TARGET_SECONDS = 2.0

LEG_RENDER = "WebSocket → UI render (the browser's own clock; nothing reports it to the server)"
# what a process with no socket (the doctor, a script) cannot see
UNMEASURED = (
    "persisted → WebSocket (measured inside the running API: GET /news/latency)",
    LEG_RENDER,
)


def unmeasured_legs(live_delivery_measured: bool) -> tuple[str, ...]:
    """The legs the running API cannot measure: always the render leg, and the delivery leg when
    live delivery is switched off (there is then nothing to measure)."""

    if live_delivery_measured:
        return (LEG_RENDER,)
    return ("persisted → WebSocket (live delivery is not running)", LEG_RENDER)


@dataclass(frozen=True)
class Leg:
    count: int
    p50_seconds: float | None
    p90_seconds: float | None
    p95_seconds: float | None
    max_seconds: float | None


@dataclass(frozen=True)
class SourceLatency:
    source_id: str
    source_name: str
    items: int
    publish_to_first_observed: Leg
    observe_to_persist: Leg
    publisher_clock_ahead: int
    backlog: int  # first seen in the feed's first successful read: history, not delay


# Every statement is a plain literal that binds its values: nothing from a request is ever part
# of the SQL text. The window is repeated in each on purpose, so none is assembled from pieces.
_PUBLISH_TO_OBSERVED = """
WITH first_read AS (
  SELECT source_id, feed_url, min(finished_at) AS done
  FROM news_ingestion_runs
  WHERE outcome = 'OK' AND finished_at IS NOT NULL
  GROUP BY source_id, feed_url
)
SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY secs),
       percentile_cont(0.9) WITHIN GROUP (ORDER BY secs),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY secs), max(secs)
FROM (
  SELECT extract(epoch FROM i.first_observed_at - i.published_at) AS secs
  FROM news_items i
  LEFT JOIN news_revisions v ON v.news_id = i.news_id AND v.revision_number = 1
  LEFT JOIN raw_news_observations o ON o.observation_id = v.observation_id
  LEFT JOIN first_read f ON f.source_id = i.source_id AND f.feed_url = o.fetched_url
  WHERE i.source_id = :source
    AND i.first_observed_at >= :since
    AND (CAST(:until AS timestamptz) IS NULL OR i.first_observed_at <= :until)
    AND (f.done IS NULL OR i.first_observed_at > f.done)
    AND i.published_at IS NOT NULL AND i.published_at <= i.first_observed_at
) x
"""
_PUBLISHER_AHEAD = """
WITH first_read AS (
  SELECT source_id, feed_url, min(finished_at) AS done
  FROM news_ingestion_runs
  WHERE outcome = 'OK' AND finished_at IS NOT NULL
  GROUP BY source_id, feed_url
)
SELECT count(*) FROM news_items i
  LEFT JOIN news_revisions v ON v.news_id = i.news_id AND v.revision_number = 1
  LEFT JOIN raw_news_observations o ON o.observation_id = v.observation_id
  LEFT JOIN first_read f ON f.source_id = i.source_id AND f.feed_url = o.fetched_url
WHERE i.source_id = :source
  AND i.first_observed_at >= :since
  AND (CAST(:until AS timestamptz) IS NULL OR i.first_observed_at <= :until)
  AND (f.done IS NULL OR i.first_observed_at > f.done)
  AND i.published_at > i.first_observed_at
"""
_BACKLOG = """
WITH first_read AS (
  SELECT source_id, feed_url, min(finished_at) AS done
  FROM news_ingestion_runs
  WHERE outcome = 'OK' AND finished_at IS NOT NULL
  GROUP BY source_id, feed_url
)
SELECT count(*) FROM news_items i
  LEFT JOIN news_revisions v ON v.news_id = i.news_id AND v.revision_number = 1
  LEFT JOIN raw_news_observations o ON o.observation_id = v.observation_id
  LEFT JOIN first_read f ON f.source_id = i.source_id AND f.feed_url = o.fetched_url
WHERE i.source_id = :source
  AND i.first_observed_at >= :since
  AND (CAST(:until AS timestamptz) IS NULL OR i.first_observed_at <= :until)
  AND f.done IS NOT NULL AND i.first_observed_at <= f.done
"""
_OBSERVE_TO_PERSIST = """
SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY secs),
       percentile_cont(0.9) WITHIN GROUP (ORDER BY secs),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY secs), max(secs)
FROM (
  SELECT extract(epoch FROM i.ingested_at - i.first_observed_at) AS secs
  FROM news_items i
  WHERE i.source_id = :source
    AND i.first_observed_at >= :since
    AND (CAST(:until AS timestamptz) IS NULL OR i.first_observed_at <= :until)
    AND NOT (i.source_id = ANY(:derived)) AND i.ingested_at >= i.first_observed_at
) x
"""
_SOURCES = """
SELECT s.source_id, s.display_name, count(i.news_id)
FROM news_sources s
JOIN news_items i ON i.source_id = s.source_id
  AND i.first_observed_at >= :since
  AND (CAST(:until AS timestamptz) IS NULL OR i.first_observed_at <= :until)
GROUP BY s.source_id, s.display_name ORDER BY s.display_name
"""


def _leg(row: Sequence[Any] | None) -> Leg:
    if row is None or not row[0]:
        return Leg(0, None, None, None, None)
    n, p50, p90, p95, mx = row
    return Leg(int(n), float(p50), float(p90), float(p95), float(mx))


async def source_latency(
    session: AsyncSession, since: datetime, until: datetime | None = None
) -> list[SourceLatency]:
    """Per source, over the items first observed in ``[since, until]``."""

    params = {"since": since, "until": until, "derived": list(DERIVED_SOURCES)}
    out: list[SourceLatency] = []
    for source_id, name, items in (await session.execute(text(_SOURCES), params)).all():
        scoped = {**params, "source": source_id}
        publish = (await session.execute(text(_PUBLISH_TO_OBSERVED), scoped)).first()
        ahead = (await session.execute(text(_PUBLISHER_AHEAD), scoped)).scalar_one()
        persist = (await session.execute(text(_OBSERVE_TO_PERSIST), scoped)).first()
        backlog = (await session.execute(text(_BACKLOG), scoped)).scalar_one()
        out.append(
            SourceLatency(
                source_id,
                name,
                int(items),
                _leg(publish),
                _leg(persist),
                int(ahead),
                int(backlog),
            )
        )
    return out
