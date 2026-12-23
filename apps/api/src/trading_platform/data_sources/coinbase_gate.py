"""Sources whose terms do not clearly cover an app given to other people (ADR-0104).

Coinbase is off unless whoever runs this from source turns it on. The installed app can never
turn it on (``Settings`` forces the setting off in desktop mode). Every client that could reach a
Coinbase host asks here before it connects, so a forgotten check elsewhere still makes no request.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from trading_platform.core.config import get_settings

COINBASE_OFF = "Coinbase is switched off: its terms do not cover this app"


class CoinbaseOffError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(COINBASE_OFF)


# The installed app asks none of these for anything (ADR-0104): Nasdaq's terms do not clearly cover
# it, and the others only add to Nasdaq's list or are not offered there. ECB news is another host.
_NOT_IN_THE_INSTALLED_APP = (
    "nasdaqtrader.com",
    "sec.gov",
    "iso20022.org",
    "treasury.gov",
    "data-api.ecb.europa.eu",
)


class NotInInstalledAppError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("this source is switched off in the installed app")


def coinbase_allowed() -> bool:
    return get_settings().market_data_coinbase_enabled


def alpaca_allowed() -> bool:
    """Never in the installed app, whose settings also ignore its keys (``OFF_IN_DESKTOP_APP``)."""

    return not get_settings().desktop_mode


def lists_allowed() -> bool:
    """May instrument lists be downloaded?"""

    return not get_settings().desktop_mode


def _is_host(host: str, name: str) -> bool:
    return host == name or host.endswith(f".{name}")


def refuse_in_installed_app(url: str) -> None:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if any(_is_host(host, name) for name in _NOT_IN_THE_INSTALLED_APP) and not lists_allowed():
        raise NotInInstalledAppError


def refuse_coinbase(url: str) -> None:
    """Raise when ``url`` is a Coinbase address and Coinbase is off."""

    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if _is_host(host, "coinbase.com") and not coinbase_allowed():
        raise CoinbaseOffError
