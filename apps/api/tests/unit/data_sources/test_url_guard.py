"""
SSRF guard (M1.32 rule 4, M9.40; CLOSEOUT 09-B1): private addresses are refused, public ones pass,
and the directory fetcher applies the guard to the first request and to every redirect hop.
"""

from __future__ import annotations

import gzip

import httpx
import pytest

from trading_platform.data_sources.directory_fetch import FetchError, HttpDirectoryFetcher
from trading_platform.data_sources.url_guard import (
    HostRefused,
    PublicHostGuard,
    is_public_address,
)

PUBLIC = ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700:4700::1111", "2001:4860:4860::8888"]
NOT_PUBLIC = [
    "127.0.0.1",
    "127.255.255.254",
    "10.0.0.5",
    "172.16.0.1",
    "172.31.255.255",
    "192.168.1.1",
    "169.254.169.254",  # the cloud metadata address
    "169.254.0.1",
    "100.64.0.1",  # shared address space
    "0.0.0.0",  # noqa: S104  (a literal under test, not a bind address)
    "224.0.0.1",
    "240.0.0.1",
    "::1",
    "::",
    "fe80::1",
    "fd00:ec2::254",  # IPv6 metadata
    "fc00::1",
    "::ffff:127.0.0.1",  # IPv4 loopback written as IPv6
    "::ffff:10.1.2.3",
    "ff02::1",
]


@pytest.mark.parametrize("address", PUBLIC)
def test_public_addresses_pass(address: str) -> None:
    assert is_public_address(address) is True


@pytest.mark.parametrize("address", NOT_PUBLIC)
def test_non_public_addresses_are_refused(address: str) -> None:
    assert is_public_address(address) is False


def test_an_ipv6_zone_id_is_not_part_of_the_address() -> None:
    assert is_public_address("fe80::1%eth0") is False


def _resolver(mapping: dict[str, list[str]]):  # type: ignore[no-untyped-def]
    async def resolve(host: str) -> list[str]:
        if host not in mapping:
            raise OSError("name not known")
        return mapping[host]

    return resolve


async def test_a_name_resolving_to_a_public_address_passes() -> None:
    await PublicHostGuard(_resolver({"data.example": ["93.184.216.34"]})).check("data.example")


async def test_a_name_resolving_to_a_private_address_is_refused() -> None:
    guard = PublicHostGuard(_resolver({"evil.example": ["10.0.0.7"]}))
    with pytest.raises(HostRefused, match="not a public address"):
        await guard.check("evil.example")


async def test_one_private_answer_among_public_ones_refuses_the_host() -> None:
    guard = PublicHostGuard(_resolver({"mixed.example": ["93.184.216.34", "127.0.0.1"]}))
    with pytest.raises(HostRefused):
        await guard.check("mixed.example")


async def test_an_ip_literal_is_checked_without_resolving() -> None:
    guard = PublicHostGuard(_resolver({}))  # a resolver that knows nothing: it must not be asked
    await guard.check("8.8.8.8")
    with pytest.raises(HostRefused):
        await guard.check("169.254.169.254")
    with pytest.raises(HostRefused):
        await guard.check("[::1]")


async def test_a_name_that_does_not_resolve_is_an_error_not_a_pass() -> None:
    with pytest.raises(HostRefused, match="does not resolve"):
        await PublicHostGuard(_resolver({})).check("nowhere.example")


async def test_an_empty_answer_or_an_empty_host_is_refused() -> None:
    with pytest.raises(HostRefused, match="no address"):
        await PublicHostGuard(_resolver({"x.example": []})).check("x.example")
    with pytest.raises(HostRefused, match="empty host"):
        await PublicHostGuard(_resolver({})).check("")


def _fetcher(handler, mapping: dict[str, list[str]]) -> tuple[HttpDirectoryFetcher, list[str]]:  # type: ignore[no-untyped-def]
    seen: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return handler(request)

    fetcher = HttpDirectoryFetcher(
        allowed_hosts=["feed.example", "other.example"],
        user_agent="t",
        transport=httpx.MockTransport(wrapped),
        guard=PublicHostGuard(_resolver(mapping)),
    )
    return fetcher, seen


async def test_a_first_request_to_a_host_that_resolves_privately_is_never_sent() -> None:
    fetcher, seen = _fetcher(
        lambda r: httpx.Response(200, content=b"x"), {"feed.example": ["10.0.0.1"]}
    )
    with pytest.raises(FetchError, match="refused"):
        await fetcher.fetch("https://feed.example/a")
    assert seen == []


async def test_a_redirect_hop_to_a_host_that_resolves_privately_is_refused_before_it_is_sent() -> (
    None
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://other.example/inner"})

    fetcher, seen = _fetcher(
        handler, {"feed.example": ["93.184.216.34"], "other.example": ["169.254.169.254"]}
    )
    with pytest.raises(FetchError, match="refused"):
        await fetcher.fetch("https://feed.example/a")
    assert seen == ["https://feed.example/a"]  # the second hop never left


async def test_public_hosts_are_fetched_as_before() -> None:
    fetcher, seen = _fetcher(
        lambda r: httpx.Response(200, content=b"ok"), {"feed.example": ["93.184.216.34"]}
    )
    body = await fetcher.fetch("https://feed.example/a")
    assert body.content == b"ok" and seen == ["https://feed.example/a"]


async def test_the_real_network_default_has_the_guard_on_and_a_test_transport_does_not() -> None:
    real = HttpDirectoryFetcher(allowed_hosts=["feed.example"], user_agent="t")
    mocked = HttpDirectoryFetcher(
        allowed_hosts=["feed.example"],
        user_agent="t",
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    assert isinstance(real._guard, PublicHostGuard)  # noqa: SLF001
    assert mocked._guard is None  # noqa: SLF001
    await real.aclose()
    await mocked.aclose()


async def test_a_gzip_bomb_is_stopped_by_the_decoded_size_limit() -> None:
    """M9.40 decompression limits: a few kilobytes on the wire, far more once decoded."""

    bomb = gzip.compress(b"\0" * 5_000_000)
    assert len(bomb) < 10_000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=bomb, headers={"Content-Encoding": "gzip"})

    fetcher = HttpDirectoryFetcher(
        allowed_hosts=["feed.example"],
        user_agent="t",
        max_bytes=100_000,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(FetchError, match="size limit"):
        await fetcher.fetch("https://feed.example/a")
    await fetcher.aclose()
