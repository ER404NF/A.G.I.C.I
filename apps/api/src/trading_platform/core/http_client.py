"""HTTP client foundation for providers (M1.41).

Source: spec/milestones/M01.md, M1.41 (HTTP client foundation for
providers). One factory in a provider-neutral location — like
``core/rate_limit.py`` (M1.22), not literally named in M1.3's tree
snapshot, but ``core/`` is exactly where cross-cutting primitives like
this belong (see ``core/__init__.py``).

Provider-specific timeout/rate/retry policy (M0 adapter configuration)
is deliberately not duplicated here — e.g. SEC's own required
User-Agent format lives in
``data_sources/providers/sec/fair_access.py`` (M0.8.2), which this
module neither replaces nor depends on.
"""

from __future__ import annotations

import httpx

from trading_platform.core.config import Settings
from trading_platform.core.constants import APP_VERSION

# All finite (M1.41: "connect/read/write/pool timeout: finite") — never
# None/unbounded, which would let a hung provider block a request
# indefinitely.
_DEFAULT_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)


def create_http_client(settings: Settings) -> httpx.AsyncClient:
    """A provider-neutral ``httpx.AsyncClient`` with M1.41's required
    defaults, all set explicitly rather than left to httpx's own
    implicit defaults:

    - finite connect/read/write/pool timeouts;
    - a User-Agent identifying this application;
    - an explicit redirect policy (never follow blindly — a redirect
      could point at an unexpected host, leaking headers/cookies);
    - TLS verification enabled. Never disable certificate verification
      to work around a development error (M1.41's own words).
    """

    return httpx.AsyncClient(
        timeout=_DEFAULT_TIMEOUT,
        headers={"User-Agent": f"{settings.app_name}/{APP_VERSION}"},
        follow_redirects=False,
        verify=True,
    )
