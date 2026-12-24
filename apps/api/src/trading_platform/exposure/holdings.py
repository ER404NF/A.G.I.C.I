"""The user's holdings and the owner names they confirmed (ADR-0105).

Suggestions are only ever suggestions. A link exists once the user confirms it, with a stated basis,
and ending one keeps the row so an earlier view can still be explained.

Names from here must not reach a log, an audit record or a web address.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.exposure.models import (
    ExposureHoldingRow,
    ExposureSettingsRow,
    FacilityOwnerRow,
    FacilitySnapshotRow,
    OwnerMatchRow,
)
from trading_platform.news.entity_resolver import normalize

MAX_HOLDINGS = 2000
MAX_NAME = 200
_MAX_SUGGESTIONS = 12
_SIMILAR = 0.86
#: words that say what form a company has, not which company it is
_FORMS = frozenset(
    "inc incorporated corp corporation co company companies llc lp llp ltd limited plc sa ag nv "
    "holding holdings group the".split()
)


class HoldingError(ValueError):
    """The change was refused and nothing was written. The text is for the user."""


class NotFound(HoldingError):
    pass


class MatchReason(StrEnum):
    SAME_NAME = "SAME_NAME"  # equal apart from words like "Inc" and spaces
    STARTS_ALIKE = "STARTS_ALIKE"  # one name begins with the other
    SIMILAR_SPELLING = "SIMILAR_SPELLING"


@dataclass(frozen=True)
class OwnerName:
    name: str
    normalized: str
    facilities: int
    newest_year: int


@dataclass(frozen=True)
class Suggestion:
    owner: OwnerName
    reason: MatchReason


@dataclass(frozen=True)
class ImportLine:
    line: int
    name: str
    ticker: str | None
    weight: Decimal | None
    problem: str | None  # why it is not added


def _core(normalized: str) -> list[str]:
    words = normalized.split()
    core = [word for word in words if word not in _FORMS]
    return core or words


def suggest(holding_name: str, owners: Iterable[OwnerName]) -> list[Suggestion]:
    """Owner names worth the user's look, best first. Pure; it links nothing."""

    wanted = _core(normalize(holding_name))
    joined = "".join(wanted)
    if len(joined) < 2:
        return []
    found: list[tuple[int, float, Suggestion]] = []
    for owner in owners:
        core = _core(owner.normalized)
        other = "".join(core)
        shorter = min(len(wanted), len(core))
        if other == joined:
            found.append((0, 0.0, Suggestion(owner, MatchReason.SAME_NAME)))
        elif wanted[:shorter] == core[:shorter] and len("".join(wanted[:shorter])) >= 3:
            found.append((1, 0.0, Suggestion(owner, MatchReason.STARTS_ALIKE)))
        else:
            matcher = SequenceMatcher(None, joined, other, autojunk=False)
            if matcher.real_quick_ratio() >= _SIMILAR and matcher.quick_ratio() >= _SIMILAR:
                ratio = matcher.ratio()
                if ratio >= _SIMILAR:
                    found.append((2, -ratio, Suggestion(owner, MatchReason.SIMILAR_SPELLING)))
    found.sort(key=lambda f: (f[0], f[1], -f[2].owner.facilities, f[2].owner.name))
    return [suggestion for _, _, suggestion in found[:_MAX_SUGGESTIONS]]


# -- reading a CSV ---------------------------------------------------------------------------------

_HEADERS = {
    "name": {"name", "company", "company name", "holding", "issuer"},
    "ticker": {"ticker", "symbol"},
    "weight": {"weight", "weight percent", "percent", "allocation"},
}


def _weight(text: str) -> Decimal | None:
    cleaned = text.strip().rstrip("%").strip()
    if not cleaned:
        return None
    if "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise HoldingError("the weight is not a number") from None
    if not value.is_finite() or not 0 <= value <= 100:
        raise HoldingError("the weight must be between 0 and 100 percent")
    return value.quantize(Decimal("0.0001"))


def clean(name: str, ticker: str | None) -> tuple[str, str | None]:
    tidy = " ".join(name.replace("\x00", "").split())
    if len(normalize(tidy)) < 2:
        raise HoldingError("a company name is needed")
    if len(tidy) > MAX_NAME:
        raise HoldingError(f"the name is longer than {MAX_NAME} characters")
    symbol = " ".join((ticker or "").replace("\x00", "").split()).upper() or None
    if symbol is not None and len(symbol) > 20:
        raise HoldingError("the ticker is longer than 20 characters")
    return tidy, symbol


def read_csv(content: str, known: Iterable[str]) -> list[ImportLine]:
    """One result per line, including why a line would not be added. Nothing is written."""

    text = content.removeprefix("\ufeff")
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = max(",;\t", key=first.count)
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter, strict=True))
    except csv.Error as exc:
        raise HoldingError("The file could not be read as a CSV.") from exc
    columns = {"name": 0, "ticker": 1, "weight": 2}
    start = 0
    for index, row in enumerate(rows):
        if any(cell.strip() for cell in row):
            titles = [normalize(cell) for cell in row]
            named = {
                key: next((i for i, title in enumerate(titles) if title in words), None)
                for key, words in _HEADERS.items()
            }
            if named["name"] is not None:
                columns = {key: at for key, at in named.items() if at is not None}
                start = index + 1
            break
    seen = set(known)
    out: list[ImportLine] = []
    for index, row in enumerate(rows[start:], start=start + 1):
        cells = [cell.strip() for cell in row]
        if not any(cells):
            continue
        if len(out) >= MAX_HOLDINGS:
            raise HoldingError(f"The file has more than {MAX_HOLDINGS} lines.")

        def cell(key: str, cells: list[str] = cells) -> str:
            at = columns.get(key)
            return cells[at] if at is not None and at < len(cells) else ""

        problem: str | None = None
        name, ticker, weight = cell("name"), cell("ticker") or None, None
        try:
            name, ticker = clean(name, ticker)
            weight = _weight(cell("weight"))
        except HoldingError as exc:
            problem = str(exc)
        if problem is None:
            if normalize(name) in seen:
                problem = "already in the list"
            seen.add(normalize(name))
        out.append(ImportLine(index, name[:MAX_NAME], ticker, weight, problem))
    return out


# -- the database ----------------------------------------------------------------------------------


@dataclass
class HoldingsService:
    session: AsyncSession
    user_id: uuid.UUID
    now: datetime

    def _audit(self, event: AuditEventName, **metadata: object) -> None:
        AuditRepository(self.session).add(
            build_audit_event(
                event,
                occurred_at=self.now,
                outcome="success",
                severity="info",
                actor_type="user",
                actor_user_id=self.user_id,
                metadata=metadata,
            )
        )

    async def enabled(self) -> bool:
        row = await self.session.get(ExposureSettingsRow, self.user_id)
        return row is not None and row.enabled

    async def switch(self, on: bool) -> None:
        row = await self.session.get(ExposureSettingsRow, self.user_id)
        if row is None:
            row = ExposureSettingsRow(owner_user_id=self.user_id)
            self.session.add(row)
        row.enabled = on
        row.changed_at = self.now
        self._audit(AuditEventName.EXPOSURE_SWITCHED, enabled=on)

    async def holdings(self) -> list[ExposureHoldingRow]:
        rows = await self.session.scalars(
            select(ExposureHoldingRow)
            .where(
                ExposureHoldingRow.owner_user_id == self.user_id,
                ExposureHoldingRow.removed_at.is_(None),
            )
            .order_by(ExposureHoldingRow.normalized_name)
        )
        return list(rows)

    async def holding(self, holding_id: uuid.UUID) -> ExposureHoldingRow:
        row = await self.session.get(ExposureHoldingRow, holding_id)
        if row is None or row.owner_user_id != self.user_id or row.removed_at is not None:
            raise NotFound("That holding is not in the list.")
        return row

    async def add(self, name: str, ticker: str | None, weight: Decimal | None) -> None:
        try:
            tidy, symbol = clean(name, ticker)
        except HoldingError as exc:
            raise HoldingError(str(exc)[0].upper() + str(exc)[1:] + ".") from None
        held = await self.holdings()
        if normalize(tidy) in {row.normalized_name for row in held}:
            raise HoldingError("That company is already in the list.")
        if len(held) >= MAX_HOLDINGS:
            raise HoldingError(f"The list is full ({MAX_HOLDINGS}).")
        self._insert(tidy, symbol, weight)
        self._audit(AuditEventName.EXPOSURE_HOLDINGS_CHANGED, added=1)

    def _insert(self, name: str, ticker: str | None, weight: Decimal | None) -> None:
        self.session.add(
            ExposureHoldingRow(
                owner_user_id=self.user_id,
                name=name,
                normalized_name=normalize(name)[:MAX_NAME],
                ticker=ticker,
                weight=weight,
                added_at=self.now,
            )
        )

    async def import_csv(self, content: str, *, apply: bool) -> list[ImportLine]:
        held = await self.holdings()
        lines = read_csv(content, {row.normalized_name for row in held})
        good = [line for line in lines if line.problem is None]
        if len(held) + len(good) > MAX_HOLDINGS:
            raise HoldingError(f"The list can hold {MAX_HOLDINGS} companies.")
        if apply and good:
            for line in good:
                self._insert(line.name, line.ticker, line.weight)
            self._audit(AuditEventName.EXPOSURE_HOLDINGS_CHANGED, added=len(good))
        return lines

    async def remove(self, holding_id: uuid.UUID) -> None:
        row = await self.holding(holding_id)
        row.removed_at = self.now
        self._audit(AuditEventName.EXPOSURE_HOLDINGS_CHANGED, removed=1)

    async def owner_names(self) -> list[OwnerName]:
        """Every owner name in the saved EPA years, once. The count is the newest year's."""

        rows = await self.session.execute(
            select(
                FacilityOwnerRow.normalized_name,
                FacilitySnapshotRow.reporting_year,
                func.min(FacilityOwnerRow.name),
                func.count(func.distinct(FacilityOwnerRow.facility_id)),
            )
            .join(
                FacilitySnapshotRow,
                FacilitySnapshotRow.snapshot_id == FacilityOwnerRow.snapshot_id,
            )
            .group_by(FacilityOwnerRow.normalized_name, FacilitySnapshotRow.reporting_year)
            .order_by(FacilitySnapshotRow.reporting_year)
        )
        newest = {
            normalized: OwnerName(name, normalized, count, year)
            for normalized, year, name, count in rows
        }
        return list(newest.values())

    async def suggestions(self, holding_id: uuid.UUID) -> list[Suggestion]:
        """Names already decided for this holding, either way, are not suggested again."""

        holding = await self.holding(holding_id)
        decided = {m.normalized_owner_name for m in await self.matches([holding.holding_id])}
        return [
            s
            for s in suggest(holding.name, await self.owner_names())
            if s.owner.normalized not in decided
        ]

    async def search(self, text: str, limit: int = 40) -> list[OwnerName]:
        words = normalize(text).split()
        if not words:
            return []
        hits = [o for o in await self.owner_names() if all(w in o.normalized for w in words)]
        return sorted(hits, key=lambda o: (-o.facilities, o.name))[:limit]

    async def matches(self, holding_ids: Sequence[uuid.UUID]) -> list[OwnerMatchRow]:
        rows = await self.session.scalars(
            select(OwnerMatchRow)
            .where(OwnerMatchRow.holding_id.in_(holding_ids), OwnerMatchRow.undone_at.is_(None))
            .order_by(OwnerMatchRow.owner_name)
        )
        return list(rows)

    async def decide(
        self,
        holding_id: uuid.UUID,
        owner_name: str,
        *,
        is_match: bool,
        basis: str,
        valid_from: date | None = None,
        valid_to: date | None = None,
    ) -> None:
        holding = await self.holding(holding_id)
        reason = " ".join(basis.split())
        if not reason:
            raise HoldingError("Say how you know this: a match needs a reason.")
        if valid_from and valid_to and valid_to < valid_from:
            raise HoldingError("The last day is before the first day.")
        normalized = normalize(owner_name)
        known = await self.session.scalar(
            select(FacilityOwnerRow.name)
            .where(FacilityOwnerRow.normalized_name == normalized)
            .limit(1)
        )
        if known is None:
            raise HoldingError("That owner name is not in the saved EPA records.")
        for match in await self.matches([holding.holding_id]):
            if match.normalized_owner_name == normalized:
                raise HoldingError("You already decided on that name. Undo that first.")
        row = OwnerMatchRow(
            match_id=uuid.uuid4(),
            holding_id=holding.holding_id,
            owner_name=known,
            normalized_owner_name=normalized,
            decision="MATCH" if is_match else "NOT_MATCH",
            basis=reason,
            valid_from=valid_from,
            valid_to=valid_to,
            confirmed_at=self.now,
        )
        self.session.add(row)
        self._audit(
            AuditEventName.EXPOSURE_MATCH_CONFIRMED,
            match_id=str(row.match_id),
            decision=row.decision,
        )

    async def undo(self, match_id: uuid.UUID) -> None:
        row = await self.session.get(OwnerMatchRow, match_id)
        if row is None or row.undone_at is not None:
            raise NotFound("That match is not active.")
        await self.holding(row.holding_id)  # it must be the user's own
        row.undone_at = self.now
        self._audit(AuditEventName.EXPOSURE_MATCH_UNDONE, match_id=str(match_id))
