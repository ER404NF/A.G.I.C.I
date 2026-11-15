"""
SSRF guard for fetchers that follow configured URLs (M1.32 rule 4, M9.40).

A fetched URL is only ever one from the project's own configuration, over https, to an allowed host
(`directory_fetch.HttpDirectoryFetcher`). That alone does not stop a name that RESOLVES somewhere
private: a mistyped or hijacked DNS record, or a configuration pointing at an internal service,
would let a "public source" read the loopback interface, a router, or a cloud metadata service. This
guard resolves the host and refuses unless EVERY address is a public one:

* refused: loopback, private (RFC 1918 and unique-local IPv6), link-local (including the cloud
  metadata address 169.254.169.254), shared address space (100.64.0.0/10), unspecified, multicast,
  reserved, and an IPv4 address written inside an IPv6 one;
* an IP literal is checked without resolving; a name that does not resolve is an error, never a
  guess.

Limit, stated plainly: the check and the connection are two lookups, so a DNS answer that changes
between them (rebinding) is not stopped here. The mitigations around it are the host allowlist and
https with certificate verification, which a private service answering for a public name could not
satisfy.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from typing import Protocol

Resolver = Callable[[str], Awaitable[list[str]]]


class HostRefused(Exception):
    """The host is not a public one (or cannot be resolved). The message is safe to show."""


class HostGuard(Protocol):
    async def check(self, host: str) -> None: ...


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(
        address.split("%", 1)[0]
    )  # an IPv6 zone id is not part of the address
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def _system_resolver(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


class PublicHostGuard:
    def __init__(self, resolver: Resolver | None = None) -> None:
        self._resolve = resolver or _system_resolver

    async def check(self, host: str) -> None:
        name = host.strip("[]").lower()
        if not name:
            raise HostRefused("empty host")
        try:
            ipaddress.ip_address(name.split("%", 1)[0])
            addresses = [name]
        except ValueError:
            try:
                addresses = await self._resolve(name)
            except OSError as exc:
                raise HostRefused(f"host {name!r} does not resolve ({type(exc).__name__})") from exc
        if not addresses:
            raise HostRefused(f"host {name!r} resolved to no address")
        private = [a for a in addresses if not is_public_address(a)]
        if private:
            raise HostRefused(f"host {name!r} is not a public address ({private[0]})")


async def self_check() -> list[str]:
    """
    What is wrong with the SSRF and decompression defences, run through the real guard and the real
    fetcher with the network faked (nothing is contacted). An empty list means they hold. `news
    doctor` prints it as the `fetch guard` gate (M9.45).
    """

    import gzip

    import httpx

    from trading_platform.data_sources.directory_fetch import FetchError, HttpDirectoryFetcher

    fails: list[str] = []
    for address in (
        "127.0.0.1",
        "10.1.2.3",
        "192.168.0.9",
        "169.254.169.254",
        "::1",
        "fd00:ec2::254",
    ):
        if is_public_address(address):
            fails.append(f"{address} was taken for a public address")
    for address in ("8.8.8.8", "2606:4700:4700::1111"):
        if not is_public_address(address):
            fails.append(f"the public address {address} was refused")

    mapping = {"public.example": ["93.184.216.34"], "inside.example": ["10.0.0.7"]}

    async def resolve(host: str) -> list[str]:
        if host not in mapping:
            raise OSError("unknown")
        return mapping[host]

    guard = PublicHostGuard(resolve)
    try:
        await guard.check("public.example")
    except HostRefused:
        fails.append("a public host was refused")
    try:
        await guard.check("inside.example")
        fails.append("a host resolving to a private address was accepted")
    except HostRefused:
        pass

    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"Location": "https://inside.example/x"})
        return httpx.Response(200, content=b"x")

    fetcher = HttpDirectoryFetcher(
        allowed_hosts=["public.example", "inside.example"],
        user_agent="doctor",
        transport=httpx.MockTransport(handler),
        guard=guard,
    )
    try:
        await fetcher.fetch("https://public.example/start")
        fails.append("a redirect to a private host was followed")
    except FetchError:
        if requests != ["https://public.example/start"]:
            fails.append("the private hop was sent before it was refused")
    finally:
        await fetcher.aclose()

    bomb = gzip.compress(bytes(3_000_000))
    bomb_fetcher = HttpDirectoryFetcher(
        allowed_hosts=["public.example"],
        user_agent="doctor",
        max_bytes=100_000,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=bomb, headers={"Content-Encoding": "gzip"})
        ),
        guard=guard,
    )
    try:
        await bomb_fetcher.fetch("https://public.example/bomb")
        fails.append("a compressed body that expands past the limit was accepted")
    except FetchError:
        pass
    finally:
        await bomb_fetcher.aclose()
    return fails
