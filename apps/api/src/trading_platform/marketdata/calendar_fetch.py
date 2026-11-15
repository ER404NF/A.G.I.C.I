"""Refresh the stored U.S. equity session calendar from Alpaca (CLOSEOUT 04-12; ADR-0081).

A calendar is DATA from a source, never weekday arithmetic (``calendar.py``): holidays and early
closes cannot be derived. Alpaca's market calendar (``providers/alpaca_calendar.py``) is parsed
by the existing ``parse_alpaca_calendar`` and stored through ``repository.store_sessions``, so a
re-fetch overwrites a day's times (an early-close correction lands) and is idempotent.

The answer is authoritative for the range that was asked: rows stored inside it that the answer no
longer lists are removed (a closure announced after the first fetch must stop answering "open").
That removal is skipped when the answer looks wrong (rows that could not be read, or days outside
the range asked for): a doubtful answer never deletes anything.

Nothing is committed here; the caller owns the transaction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.parsers.common import NotADataFileError, SchemaMismatchError
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.calendar import US_EQUITY_GROUP, parse_alpaca_calendar
from trading_platform.marketdata.providers.errors import ProviderError

SOURCE_ID = "alpaca_calendar"


class CalendarSource(Protocol):
    async def fetch(self, start: date, end: date) -> bytes: ...


@dataclass
class CalendarRefreshReport:
    requested_from: date
    requested_to: date
    days_returned: int = 0
    rows_stored: int = 0
    rows_removed: int = 0
    unparsable: int = 0
    outside_range: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str | None = None  # set when nothing was changed because the fetch or the parse failed


async def refresh_us_equity_calendar(
    session: AsyncSession,
    source: CalendarSource,
    start: date,
    end: date,
    *,
    observed_at: datetime,
) -> CalendarRefreshReport:
    report = CalendarRefreshReport(requested_from=start, requested_to=end)
    try:
        body = await source.fetch(start, end)
    except ProviderError as exc:
        report.error = str(exc)  # already free of keys and response bodies
        return report
    try:
        parsed = parse_alpaca_calendar(body)
    except (SchemaMismatchError, NotADataFileError) as exc:
        report.error = f"the calendar answer could not be read: {exc}"
        return report

    inside = [row for row in parsed.records if start <= row.session_date <= end]
    report.outside_range = len(parsed.records) - len(inside)
    report.unparsable = parsed.unparsable
    report.days_returned = len({row.session_date for row in inside})
    report.warnings = [f"{w.code}: {w.message}" for w in parsed.warnings]
    if report.outside_range:
        report.warnings.append(
            f"{report.outside_range} session row(s) fell outside {start}..{end} and were ignored: "
            "the answer does not mean what the request assumed"
        )

    report.rows_stored = await repo.store_sessions(
        session, inside, source_id=SOURCE_ID, observed_at=observed_at
    )
    if report.unparsable or report.outside_range:
        report.warnings.append("stored rows the answer no longer lists were NOT removed")
    elif not inside:
        # a range of only weekends and holidays is a legitimate empty answer, but so is an outage
        # that answers nothing: it never decides that stored days are gone
        stored, _, _ = await repo.calendar_summary(session, US_EQUITY_GROUP, start, end)
        if stored:
            report.warnings.append(
                f"the answer lists no market days but {stored} stored row(s) fall in the range: "
                "they were NOT removed"
            )
    else:
        report.rows_removed = await repo.delete_sessions_not_listed(
            session,
            US_EQUITY_GROUP,
            start,
            end,
            {(row.session_date, row.session_kind.value) for row in inside},
        )
    return report
