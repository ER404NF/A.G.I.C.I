"""Fetch, parse and store corporate actions for some symbols (CLOSEOUT 04-06; ADR-0085).

Mirrors ``calendar_fetch``: the source returns raw pages, the pure parser reads them, the repository
stores them, and the caller owns the transaction. Rules:

* a page that cannot be read as the documented envelope stops the run with the error in the report;
  what earlier pages already stored stays in the caller's (uncommitted) transaction;
* an action whose symbol is not in the instrument master is STORED with no instrument and counted,
  never dropped; a symbol that names more than one instrument is NOT guessed: the action is stored
  unmapped and the ambiguity is reported;
* the run never decides that an action the provider no longer lists is gone: nothing is deleted.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.corporate_actions import (
    CorporateAction,
    CorporateActionError,
    parse_alpaca_corporate_actions,
)
from trading_platform.marketdata.providers.errors import ProviderError

#: a loop guard: 200 pages of up to 1,000 actions is far beyond any range asked for here
MAX_PAGES = 200


class CorporateActionSource(Protocol):
    async def fetch_page(
        self,
        symbols: Sequence[str],
        start: date,
        end: date,
        *,
        types: Sequence[str] = (),
        page_token: str | None = None,
    ) -> bytes: ...


@dataclass
class CorporateActionRefreshReport:
    symbols: list[str]
    requested_from: date
    requested_to: date
    pages: int = 0
    actions_returned: int = 0
    inserted: int = 0
    revised: int = 0
    unchanged: int = 0
    unmapped: int = 0  # stored without an instrument: the symbol is not in the master
    ambiguous_symbols: list[str] = field(default_factory=list)
    unparsable: int = 0
    unknown_types: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


async def _instrument_ids(
    session: AsyncSession, symbols: Sequence[str]
) -> tuple[dict[str, uuid.UUID], list[str]]:
    rows = (
        await session.execute(
            select(Instrument.display_symbol, Instrument.instrument_id).where(
                Instrument.display_symbol.in_(list(symbols))
            )
        )
    ).all()
    by_symbol: dict[str, list[uuid.UUID]] = {}
    for symbol, instrument_id in rows:
        by_symbol.setdefault(symbol, []).append(instrument_id)
    mapped = {s: ids[0] for s, ids in by_symbol.items() if len(ids) == 1}
    ambiguous = sorted(s for s, ids in by_symbol.items() if len(ids) > 1)
    return mapped, ambiguous


async def refresh_corporate_actions(
    session: AsyncSession,
    source: CorporateActionSource,
    symbols: Sequence[str],
    start: date,
    end: date,
    *,
    observed_at: datetime,
    types: Sequence[str] = (),
) -> CorporateActionRefreshReport:
    wanted = sorted({s.strip().upper() for s in symbols if s.strip()})
    report = CorporateActionRefreshReport(symbols=wanted, requested_from=start, requested_to=end)
    collected: list[CorporateAction] = []
    token: str | None = None
    for _ in range(MAX_PAGES):
        try:
            body = await source.fetch_page(wanted, start, end, types=types, page_token=token)
            page = parse_alpaca_corporate_actions(body)
        except ProviderError as exc:
            report.error = str(exc)  # already free of keys and response bodies
            return report
        except CorporateActionError as exc:
            report.error = f"the answer could not be read: {exc}"
            return report
        report.pages += 1
        collected.extend(page.actions)
        report.unparsable += page.unparsable
        for key, count in page.unknown_types.items():
            report.unknown_types[key] = report.unknown_types.get(key, 0) + count
        token = page.next_page_token
        if not token:
            break
    else:
        report.error = "the provider kept paging: stopped"
        return report

    report.actions_returned = len(collected)
    asked = set(wanted)
    foreign = [a for a in collected if a.symbol not in asked]
    if foreign:
        report.warnings.append(
            f"{len(foreign)} action(s) are about symbols that were not asked for (e.g. the "
            "new side of a merger); they are stored and left unmapped"
        )
    mapped, report.ambiguous_symbols = await _instrument_ids(
        session, sorted({a.symbol for a in collected})
    )
    stored = await repo.store_corporate_actions(
        session, collected, observed_at=observed_at, instrument_ids=mapped
    )
    report.inserted, report.revised, report.unchanged = (
        stored.inserted,
        stored.revised,
        stored.unchanged,
    )
    report.unmapped = sum(1 for a in collected if a.symbol not in mapped)
    if report.unmapped:
        report.warnings.append(
            f"{report.unmapped} action(s) have no instrument in the master (kept, unmapped)"
        )
    if report.ambiguous_symbols:
        report.warnings.append(
            "symbol(s) naming more than one instrument were NOT guessed: "
            + ", ".join(report.ambiguous_symbols)
        )
    if report.unparsable:
        report.warnings.append(f"{report.unparsable} item(s) could not be read and were not stored")
    if report.unknown_types:
        report.warnings.append(
            "type(s) this build does not know were not stored: "
            + ", ".join(f"{k} ({n})" for k, n in sorted(report.unknown_types.items()))
        )
    return report
