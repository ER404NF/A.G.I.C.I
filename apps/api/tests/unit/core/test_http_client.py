"""M1.41: the provider-neutral HTTP client factory.

Constructing an ``httpx.AsyncClient`` never opens a connection (lazy,
like SQLAlchemy engines) — so this is tested purely at the
configuration level, no network needed.
"""

import ssl

from trading_platform.core.http_client import create_http_client


async def test_all_four_timeouts_are_finite(settings_factory) -> None:
    client = create_http_client(settings_factory())
    try:
        timeout = client.timeout
        assert timeout.connect is not None and timeout.connect > 0
        assert timeout.read is not None and timeout.read > 0
        assert timeout.write is not None and timeout.write > 0
        assert timeout.pool is not None and timeout.pool > 0
    finally:
        await client.aclose()


async def test_user_agent_identifies_the_application(settings_factory) -> None:
    client = create_http_client(settings_factory(app_name="trading-platform"))
    try:
        assert client.headers["user-agent"] == "trading-platform/0.1.0"
    finally:
        await client.aclose()


async def test_redirects_are_not_followed_by_default(settings_factory) -> None:
    client = create_http_client(settings_factory())
    try:
        assert client.follow_redirects is False
    finally:
        await client.aclose()


async def test_tls_verification_is_enabled(settings_factory) -> None:
    client = create_http_client(settings_factory())
    try:
        # No public attribute exposes this on httpx.AsyncClient; reach
        # into the underlying connection pool's SSL context to confirm
        # verification is genuinely on, not just assumed from the
        # `verify=True` call site.
        ssl_context = client._transport._pool._ssl_context
        assert ssl_context.verify_mode == ssl.CERT_REQUIRED
        assert ssl_context.check_hostname is True
    finally:
        await client.aclose()
