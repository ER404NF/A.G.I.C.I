"""How many agent browsers may be open at once on this computer. In memory, one process."""

from __future__ import annotations

from collections.abc import Callable

from trading_platform.browsers.port import BrowserHandle, BrowserPort


class BrowserLimitReached(Exception):  # noqa: N818 - reads better than BrowserLimitReachedError
    """This computer is already running as many agent browsers as it is set for."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"this computer is set for {limit} agent browsers at a time")
        self.limit = limit


class BrowserPool:
    def __init__(self, port: BrowserPort, limit: Callable[[], int]) -> None:
        self._port = port
        self._limit = limit
        self._open: dict[str, BrowserHandle] = {}

    @property
    def port(self) -> BrowserPort:
        return self._port

    @property
    def open_count(self) -> int:
        return len(self._open)

    @property
    def limit(self) -> int:
        return self._limit()

    async def open(self, label: str) -> BrowserHandle:
        limit = self._limit()
        if len(self._open) >= limit:
            raise BrowserLimitReached(limit)
        handle = await self._port.open(label)
        self._open[handle.browser_id] = handle
        return handle

    async def close(self, browser_id: str) -> None:
        if self._open.pop(browser_id, None) is not None:
            await self._port.close(browser_id)
