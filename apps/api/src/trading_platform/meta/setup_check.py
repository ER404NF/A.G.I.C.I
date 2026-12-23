"""The first-run setup check: what each connection unlocks, whether it is set, how to set it.

Only PRESENCE of a setting is ever read (``provider_credentials_present`` returns booleans), so
no key can reach a response. A market whose connector does not exist yet says so; having its key
does not make it work.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.config import OFF_IN_DESKTOP_APP, provider_credentials_present
from trading_platform.instruments.enums import InstrumentType
from trading_platform.instruments.models import Instrument


class SetupState(StrEnum):
    READY = "READY"
    NEEDS_ACTION = "NEEDS_ACTION"  # the user can do it now
    NOT_BUILT = "NOT_BUILT"  # this version cannot use it yet


@dataclass(frozen=True)
class Connection:
    id: str
    title: str
    unlocks: str
    cost: str
    env_vars: tuple[str, ...]
    steps: tuple[str, ...]
    url: str | None
    note: str | None = None
    built: bool = True


_ADD = "Add the line(s) to the file named .env in the app folder, then restart the app."
# The installed app (ADR-0103) has a form for keys and a button for the list, and no .env.
_ADD_IN_APP = "Enter it here and save. The app then offers to restart itself."

# In the installed app only: nothing there can bring US stocks (ADR-0103).
_NO_US_STOCKS = Connection(
    id="us_stocks",
    title="US stocks",
    unlocks="US stocks and ETFs",
    cost="Not available",
    env_vars=(),
    steps=("Nothing to do.",),
    url=None,
    note="US stocks: not available in this version.",
    built=False,
)
# Only where a developer switched it on; the installed app never can (core/config.py).
# The web app takes the item "crypto" as its only signal for crypto prices: keep the id, and say
# READY only when a source really works.
_COINBASE = Connection(
    id="crypto",
    title="Crypto (Coinbase public data)",
    unlocks="Crypto prices and charts",
    cost="Free, no key",
    env_vars=(),
    steps=("Nothing to do.",),
    url=None,
)

CONNECTIONS: tuple[Connection, ...] = (
    Connection(
        id="crypto",
        title="Crypto prices",
        unlocks="Crypto prices and charts",
        cost="Not available",
        env_vars=(),
        steps=("Nothing to do.",),
        url=None,
        note=("Not available in this version. No exchange has given permission for its data yet."),
        built=False,
    ),
    Connection(
        id="us_market",
        title="US market data (Alpaca)",
        unlocks="US stock and ETF data",
        cost="Free key",
        env_vars=("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY"),
        steps=(
            "Create a free account at alpaca.markets.",
            "Switch the dashboard to Paper Trading and generate an API key and secret.",
            _ADD,
        ),
        url="https://alpaca.markets",
        note=(
            "Free data comes from one US exchange (IEX), not the whole market. This connector was "
            "built from Alpaca's documentation and has not yet been tried with a real key."
        ),
    ),
    Connection(
        id="forex",
        title="Forex (Tiingo)",
        unlocks="Live currency pairs",
        cost="Free token",
        env_vars=("TIINGO_API_KEY",),
        steps=(
            "Create a free account at tiingo.com.",
            "Copy the API token from your account page.",
            _ADD,
        ),
        url="https://www.tiingo.com",
        note="Not yet tried with a real token.",
    ),
    Connection(
        id="sec_filings",
        title="US company filings (SEC)",
        unlocks="Company filings and fundamentals from the SEC",
        cost="Free, needs your contact email",
        env_vars=("SEC_USER_AGENT_CONTACT_EMAIL",),
        steps=(
            "The SEC asks every program to say who is asking.",
            "Choose an email address you are happy to send to the SEC.",
            _ADD,
        ),
        url="https://www.sec.gov/os/accessing-edgar-data",
    ),
    Connection(
        id="turkey",
        title="Turkish markets (your Matriks account)",
        unlocks="Borsa Istanbul data in its own section",
        cost="Your paid Matriks subscription",
        env_vars=(),
        steps=("Ask Matriks whether your subscription includes API access to data.",),
        url="https://www.matriksdata.com",
        built=False,
    ),
    Connection(
        id="broker",
        title="Your trading account (ActivTrades)",
        unlocks="Real balance and, much later, real orders",
        cost="Your broker account",
        env_vars=(),
        steps=(
            "Ask ActivTrades support to enable client API access on your account, on a demo "
            "account too if they allow it.",
        ),
        url="https://www.activtrades.com",
        note="Real-money trading stays locked in this version.",
        built=False,
    ),
)


@dataclass(frozen=True)
class Item:
    connection: Connection
    state: SetupState


def _in_app(connection: Connection) -> Connection:
    steps = tuple(_ADD_IN_APP if step == _ADD else step for step in connection.steps)
    return replace(connection, steps=steps)


async def _instrument_list(session: AsyncSession, *, desktop: bool) -> Item:
    count = select(func.count()).select_from(Instrument)
    if desktop:
        listing = Connection(
            id="instruments",
            title="Instrument list",
            unlocks="Search finds the built-in currency pairs",
            cost="Free, built in",
            env_vars=(),
            steps=("Nothing to do. If this stays open, close the app and start it again.",),
            url=None,
        )
    else:
        # the currency pairs the app adds itself do not count: the list still has to be loaded
        count = count.where(Instrument.instrument_type != InstrumentType.FX_SPOT_PAIR.value)
        listing = Connection(
            id="instruments",
            title="Instrument list",
            unlocks="Search: there is nothing to find until it is loaded",
            cost="Free, no key",
            env_vars=(),
            steps=(
                "Open a terminal in the app folder.",
                "Run: cd apps/api",
                "Run: uv run trading-platform instrument-master refresh --all",
            ),
            url=None,
        )
    ready = bool(await session.scalar(count))
    return Item(listing, SetupState.READY if ready else SetupState.NEEDS_ACTION)


async def setup_items(
    session: AsyncSession, *, desktop: bool = False, coinbase: bool = False
) -> list[Item]:
    items = [await _instrument_list(session, desktop=desktop)]
    if desktop:
        items.append(Item(_NO_US_STOCKS, SetupState.NOT_BUILT))
    present = provider_credentials_present([v for c in CONNECTIONS for v in c.env_vars])
    for listed in CONNECTIONS:
        connection = _COINBASE if coinbase and listed.id == _COINBASE.id else listed
        if desktop and not OFF_IN_DESKTOP_APP.isdisjoint(connection.env_vars):
            continue  # the installed app cannot use it, so it does not ask for it
        if not connection.built:
            state = SetupState.NOT_BUILT
        elif all(present[name] for name in connection.env_vars):
            state = SetupState.READY
        else:
            state = SetupState.NEEDS_ACTION
        items.append(Item(_in_app(connection) if desktop else connection, state))
    return items
