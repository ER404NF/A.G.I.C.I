"""HTTP acquisition of published reference-data files (M3.7.1, M3.7.2).

Lives under ``data_sources`` because that is the only place allowed to import an HTTP client
(M1.32 rule 11); feature code (``instruments``) consumes it and never touches httpx.

Every response is untrusted input, so the fetcher is deliberately small and defensive:

* https only, and only to an explicit host allowlist; redirects are followed manually, at most
  3, and only to allowed hosts, so a hijacked redirect cannot send it elsewhere;
* before every request (each redirect hop too) the host must resolve to PUBLIC addresses only
  (`url_guard`: no loopback, private, link-local or metadata address); the guard is on whenever the
  fetcher uses the real network and can be injected for tests;
* streamed with a hard byte cap (no unbounded memory from a hostile/huge body);
* bounded connect/read timeouts, TLS verification on;
* conditional requests via ``If-None-Match`` / ``If-Modified-Since``; ``304`` is a successful
  check that returns no body;
* a 200 whose body is an HTML challenge page is NOT rejected here — the parsers and anomaly
  gates detect that from the bytes (M3.7.3) and the raw evidence is kept.

No database work happens here, so no transaction is ever open during a download.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from types import TracebackType
from urllib.parse import urljoin, urlparse

import httpx

from trading_platform.data_sources.coinbase_gate import (
    CoinbaseOffError,
    NotInInstalledAppError,
    refuse_coinbase,
    refuse_in_installed_app,
)
from trading_platform.data_sources.retry import parse_retry_after
from trading_platform.data_sources.url_guard import HostGuard, HostRefused, PublicHostGuard

MAX_BYTES = 64 * 1024 * 1024
MAX_REDIRECTS = 3
_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)


class FetchError(RuntimeError):
    """Network/HTTP failure. The message is safe to show (no headers, no credentials).

    ``status_code`` is the HTTP status when the server answered (None otherwise), ``retry_after``
    the server's own ``Retry-After`` in seconds, and ``transient`` is True for a failure of the
    network itself (a timeout, a dropped connection), as opposed to a refused URL or an answer the
    server gave, so a caller can tell what is worth retrying (M0.39, M9.37).
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
        transient: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.transient = transient


@dataclass(frozen=True)
class FetchedBody:
    url: str
    content: bytes
    etag: str | None
    last_modified: str | None


@dataclass(frozen=True)
class NotModified:
    """``304``: unchanged since the previous fetch."""

    url: str


class HttpDirectoryFetcher:
    def __init__(
        self,
        *,
        allowed_hosts: Collection[str],
        user_agent: str,
        max_bytes: int = MAX_BYTES,
        allow_http: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        guard: HostGuard | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(transport=transport, verify=True, follow_redirects=False)
        # with the real network the guard is always on; a test that supplies a fake transport has no
        # real DNS to ask and may inject its own guard or none
        self._guard: HostGuard | None = (
            guard if guard is not None else (PublicHostGuard() if transport is None else None)
        )
        self._hosts = {h.lower() for h in allowed_hosts}
        self._user_agent = user_agent
        self._max_bytes = max_bytes
        self._allow_http = allow_http

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> HttpDirectoryFetcher:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    def _check_url(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme != "https" and not (self._allow_http and parsed.scheme == "http"):
            raise FetchError(f"refusing non-https URL scheme {parsed.scheme!r}")
        host = (parsed.hostname or "").lower()
        if host not in self._hosts:
            raise FetchError(f"host {host!r} is not an allowed source host")
        return url

    async def fetch(
        self,
        url: str,
        *,
        previous_etag: str | None = None,
        previous_last_modified: str | None = None,
        user_agent: str | None = None,
    ) -> FetchedBody | NotModified:
        target = self._check_url(url)
        headers = {"User-Agent": user_agent or self._user_agent, "Accept": "*/*"}
        if previous_etag:
            headers["If-None-Match"] = previous_etag
        if previous_last_modified:
            headers["If-Modified-Since"] = previous_last_modified

        for _ in range(MAX_REDIRECTS + 1):
            if self._guard is not None:
                try:
                    refuse_coinbase(target)
                    refuse_in_installed_app(target)
                    await self._guard.check(urlparse(target).hostname or "")
                except (CoinbaseOffError, NotInInstalledAppError, HostRefused) as exc:
                    raise FetchError(f"refused: {exc}") from exc
            try:
                async with self._client.stream(
                    "GET", target, headers=headers, follow_redirects=False, timeout=_TIMEOUT
                ) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError("redirect without a Location header")
                        target = self._check_url(urljoin(target, location))
                        continue
                    if response.status_code == 304:
                        return NotModified(url)
                    if response.status_code != 200:
                        raise FetchError(
                            f"unexpected HTTP status {response.status_code}",
                            status_code=response.status_code,
                            retry_after=parse_retry_after(response.headers),
                        )
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > self._max_bytes:
                        raise FetchError("response is larger than the size limit")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > self._max_bytes:
                            raise FetchError("response exceeded the size limit")
                    return FetchedBody(
                        url=url,
                        content=bytes(body),
                        etag=response.headers.get("etag"),
                        last_modified=response.headers.get("last-modified"),
                    )
            except httpx.HTTPError as exc:
                raise FetchError(f"network error: {type(exc).__name__}", transient=True) from exc
        raise FetchError("too many redirects")


def filename_from_url(url: str) -> str:
    name = urlparse(url).path.rsplit("/", 1)[-1]
    return name if name and "/" not in name and name not in {".", ".."} else "download"
