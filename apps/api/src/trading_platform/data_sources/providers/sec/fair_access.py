"""SEC fair-access compliance: User-Agent and rate limiting.

Source: spec/milestones/M00.md M0.8.2 (required User-Agent), M0.8.11
(rate limiter: internal limit below SEC's published 10 req/sec maximum).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

import httpx

from trading_platform.data_sources.cache import FileResponseCache
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp, RetryPolicy
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter
from trading_platform.data_sources.retry import RETRYABLE_STATUS_CODES

#: SEC's published maximum is 10 requests/second; M0.8.11 keeps headroom below it.
SEC_SAFE_REQUESTS_PER_SECOND = 8
SEC_BURST = 8

WWW_BASE_URL = "https://www.sec.gov"
DATA_BASE_URL = "https://data.sec.gov"


def build_user_agent(app_name: str, contact_email: str) -> str:
    """M0.8.2: 'Sample Company Name AdminContact@domain.com' — never a bare HTTP client string."""
    if not app_name or not app_name.strip():
        raise ValueError("app_name must not be empty")
    if not contact_email or "@" not in contact_email:
        raise ValueError("contact_email must be a valid-looking email address")
    return f"{app_name} {contact_email}"


def build_sec_rate_limiter(*, clock: Callable[[], float] | None = None) -> TokenBucketRateLimiter:
    kwargs: dict[str, Any] = {"capacity": SEC_BURST}
    if clock is not None:
        kwargs["clock"] = clock
    return TokenBucketRateLimiter(SEC_SAFE_REQUESTS_PER_SECOND * 60, **kwargs)


#: M0.39 / M0.46: "do not hammer SEC after a 403/429". A 5xx is retried on the schedule; a 429
#: or a 403 is returned at once so the caller backs off and checks the User-Agent.
SEC_RETRY_POLICY = RetryPolicy(retry_statuses=RETRYABLE_STATUS_CODES - {429})


#: Company Facts change when a company files (a new quarter, an amendment), so a cached copy is only
#: reused for an hour (M0.38: "refresh because new filings add facts and amendments can appear").
COMPANY_FACTS_TTL = timedelta(hours=1)


@dataclass(frozen=True)
class CacheRule:
    cacheable: bool
    max_age: timedelta | None = None  # None with cacheable=True: keep indefinitely


NOT_CACHED = CacheRule(False)


def cache_rule(url: str) -> CacheRule:
    """What M0.38 allows to be cached for this SEC URL.

    * A filing document ``/Archives/edgar/data/<cik>/<accession>/<document>`` is identified by its
      accession and never changes: cached indefinitely.
    * Company Facts are cached for ``COMPANY_FACTS_TTL`` only.
    * Everything else (submissions, the ticker map, the filing-discovery feed, directory listings)
      is how the system learns what is new, so it is never served from disk.
    """

    parts = [part for part in urlparse(url).path.split("/") if part]
    if parts[:3] == ["Archives", "edgar", "data"] and len(parts) >= 6:
        return CacheRule(True, None)
    if parts[:3] == ["api", "xbrl", "companyfacts"]:
        return CacheRule(True, COMPANY_FACTS_TTL)
    return NOT_CACHED


def decode_body(body: bytes, content_type: str | None) -> str:
    """The text of a cached body, using the charset the server declared (utf-8 otherwise)."""

    charset = "utf-8"
    if content_type and "charset=" in content_type.lower():
        charset = content_type.lower().split("charset=", 1)[1].split(";", 1)[0].strip() or "utf-8"
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


class SecHttpClient:
    """Shared HTTP mechanics for every SEC endpoint: User-Agent + rate limiting.

    Endpoint-specific modules (`ticker_map.py`, `submissions.py`,
    `companyfacts.py`) call `get_json` and stay ignorant of fair-access
    compliance details.
    """

    def __init__(
        self,
        *,
        app_name: str,
        contact_email: str,
        transport: httpx.BaseTransport | None = None,
        rate_limiter: TokenBucketRateLimiter | None = None,
        sleep: Callable[[float], None] | None = None,
        http: ProviderHttp | None = None,
        cache: FileResponseCache | None = None,
    ) -> None:
        self._cache = cache
        self._headers = {
            "User-Agent": build_user_agent(app_name, contact_email),
            "Accept-Encoding": "gzip, deflate",
        }
        self._rate_limiter = rate_limiter if rate_limiter is not None else build_sec_rate_limiter()
        self._sleep = sleep if sleep is not None else time.sleep
        self._client = (
            http
            if http is not None
            else ProviderHttp(
                provider="sec_edgar",
                transport=transport,
                rate_limiter=self._rate_limiter,
                retry=SEC_RETRY_POLICY,
                sleep=self._sleep,
            )
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SecHttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self, url: str) -> httpx.Response:
        response = self._client.get(url, headers=self._headers)
        response.raise_for_status()
        return response

    def probe(self, url: str) -> ProviderHealth:
        """M0.37: one request with the declared User-Agent and no retry."""
        return self._client.probe(url, headers=self._headers)

    def _body(self, url: str) -> tuple[bytes, str | None]:
        """The response body, from the disk cache when M0.38 allows it, else from the SEC."""

        rule = cache_rule(url)
        if self._cache is not None and rule.cacheable:
            hit = self._cache.get(url, max_age=rule.max_age)
            if hit is not None:
                return hit.body, hit.content_type
        response = self._get(url)
        content_type = response.headers.get("content-type")
        if self._cache is not None and rule.cacheable:
            self._cache.put(url, response.content, content_type=content_type)
        return response.content, content_type

    def get_json(self, url: str) -> dict:
        body, _ = self._body(url)
        return json.loads(body)

    def get_text(self, url: str) -> str:
        body, content_type = self._body(url)
        return decode_body(body, content_type)

    def get_bytes(self, url: str) -> bytes:
        """A document exactly as the SEC sent it (M0.8.8: store the raw filing)."""

        return self._body(url)[0]
