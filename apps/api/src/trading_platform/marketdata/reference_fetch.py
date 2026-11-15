"""Fetch ECB and US Treasury reference data from the real sources and persist it
(M4.30, M4.31, M4.122 ``reference-data refresh``).

The parsers and persistence (``marketdata.reference``) and the hardened HTTP client
(``data_sources.directory_fetch.HttpDirectoryFetcher``, M3.7.1-M3.7.2) already existed and were
already tested; this module is only the real network call connecting them, built after live-
verifying both real responses on 2026-10-10 (see ``docs/evidence/M04-gate.md``):

* ECB: ``GET {base}/data/EXR/D..EUR.SP00.A?format=csvdata&startPeriod=...&endPeriod=...`` — the
  empty ``CURRENCY`` key segment is a real, documented SDMX wildcard that returns every currency
  ECB publishes a daily reference rate for (confirmed live: ~29 rows for one day), not a
  hand-picked subset.
* US Treasury: ``GET {base}/resource-center/.../daily-treasury-rates.csv/{year}/all`` with
  ``type=daily_treasury_yield_curve`` — one CSV per calendar year; fetching the whole year every
  time is deliberate (cheap, and ``write_observations`` is already idempotent, so repeating
  unchanged rows only moves ``last_seen_at``).

No ETag/conditional-request caching is implemented here (``HttpDirectoryFetcher`` supports it,
but nothing yet persists a previous ETag for this job to send) — a plain fetch every run, left as
a documented gap rather than invented state-tracking.

Both sources' real base URL comes from the M0 provider registry (``config/data_sources.yaml``),
not a hardcoded constant, so ``allowed_hosts`` and the URL stay a single source of truth.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.data_sources.directory_fetch import (
    FetchError,
    HttpDirectoryFetcher,
    NotModified,
)
from trading_platform.data_sources.registry import ProviderRegistry
from trading_platform.instruments.parsers.common import ParseResult
from trading_platform.marketdata.reference import (
    ECB_PROVIDER,
    TREASURY_PROVIDER,
    ReferenceRecord,
    ReferenceWrite,
    parse_ecb_observations,
    parse_treasury_par_yields,
    write_observations,
)

DEFAULT_ECB_LOOKBACK_DAYS = 10


@dataclass
class ReferenceFetchReport:
    source: str
    url: str
    fetched: bool  # False for a 304 Not Modified (nothing to parse)
    total_rows: int = 0
    unparsable: int = 0
    write: ReferenceWrite | None = None
    warning_count: int = 0
    error: str | None = None


def registry_host(registry: ProviderRegistry, provider_id: str, base_url_key: str) -> str:
    """The hostname from the M0 registry's own declared base URL (never a second guess)."""

    base_url = registry.get(provider_id).base_urls[base_url_key]
    host = urlparse(base_url).hostname
    if host is None:
        raise ValueError(f"{provider_id}: base_urls[{base_url_key!r}] has no host: {base_url!r}")
    return host


def _ecb_url(registry: ProviderRegistry, *, start: date, end: date) -> str:
    base = registry.get(ECB_PROVIDER).base_urls["rest"]
    return (
        f"{base}/data/EXR/D..EUR.SP00.A"
        f"?format=csvdata&startPeriod={start.isoformat()}&endPeriod={end.isoformat()}"
    )


def _treasury_url(registry: ProviderRegistry, *, year: int) -> str:
    base = registry.get(TREASURY_PROVIDER).base_urls["csv"]
    return (
        f"{base}/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all"
        f"?type=daily_treasury_yield_curve&field_tdr_date_value={year}"
    )


async def _fetch_and_store(
    session: AsyncSession,
    fetcher: HttpDirectoryFetcher,
    *,
    source: str,
    url: str,
    parse: Callable[[bytes], ParseResult[ReferenceRecord]],
    now: datetime,
) -> ReferenceFetchReport:
    try:
        fetched = await fetcher.fetch(url)
    except FetchError as exc:
        return ReferenceFetchReport(source=source, url=url, fetched=False, error=str(exc))
    if isinstance(fetched, NotModified):
        return ReferenceFetchReport(source=source, url=url, fetched=False)
    result = parse(fetched.content)
    write = await write_observations(session, result.records, now=now)
    return ReferenceFetchReport(
        source=source,
        url=url,
        fetched=True,
        total_rows=result.total_rows,
        unparsable=result.unparsable,
        write=write,
        warning_count=len(result.warnings),
    )


async def refresh_ecb(
    session: AsyncSession,
    fetcher: HttpDirectoryFetcher,
    registry: ProviderRegistry,
    *,
    now: datetime,
    lookback_days: int = DEFAULT_ECB_LOOKBACK_DAYS,
) -> ReferenceFetchReport:
    end = now.date()
    start = end - timedelta(days=lookback_days)
    return await _fetch_and_store(
        session,
        fetcher,
        source=ECB_PROVIDER,
        url=_ecb_url(registry, start=start, end=end),
        parse=parse_ecb_observations,
        now=now,
    )


async def refresh_treasury(
    session: AsyncSession,
    fetcher: HttpDirectoryFetcher,
    registry: ProviderRegistry,
    *,
    now: datetime,
    year: int | None = None,
) -> ReferenceFetchReport:
    return await _fetch_and_store(
        session,
        fetcher,
        source=TREASURY_PROVIDER,
        url=_treasury_url(registry, year=year or now.year),
        parse=parse_treasury_par_yields,
        now=now,
    )
