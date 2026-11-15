"""Instrument search: projection rebuild + ranked lookup (M3.11).

Search NEVER calls an external provider: it reads the ``instrument_search_*``
projection, which ``rebuild_search_index`` derives entirely from canonical
identity tables (so it is disposable and rebuildable, M3.10).

Ranking (M3.11.4) is a deterministic heuristic, NOT a probability. Retrieval is in
stages (M3.11.5): A exact, B prefix, C fuzzy trigram. The fuzzy stage is skipped
when A+B already fill the requested limit with strong matches. Final order is
``score DESC, active DESC, primary_symbol, market_mic, instrument_id``.

SQL construction note: every f-string below interpolates ONLY module constants and the
``where`` fragment built by ``_filter_sql`` from a fixed set of clauses. All user-derived
values (query text, MIC, country, ...) travel as bound parameters, and LIKE wildcards in
the query are escaped, so the S608 heuristic is a false positive here.
"""
# ruff: noqa: S608

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import AliasType, InstrumentType, LifecycleStatus
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentSearchAlias,
    InstrumentSearchDocument,
    ProviderInstrument,
    Venue,
)
from trading_platform.instruments.normalization import GenericNameNormalizer, fold_turkish

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
MAX_QUERY_CHARS = 200
# tuned against tests/fixtures/instrument_search_golden.json (M3.11.9), not the DB default
SYMBOL_TRIGRAM_THRESHOLD = 0.4
NAME_WORD_SIMILARITY_THRESHOLD = 0.45
_CANDIDATE_CAP = 200

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SYMBOL_SEPARATORS = re.compile(r"[.\-/_\s]+")
_NAMES = GenericNameNormalizer(turkish=True)


def normalize_symbol_text(value: str) -> str:
    """Separator-free, accent/Turkish-folded key: ``BRK.B``/``BRK-B``/``brk b`` -> ``brkb``."""

    return _SYMBOL_SEPARATORS.sub("", fold_turkish(value.strip()))


def normalize_name_text(value: str) -> str:
    return _NAMES.normalize_for_search(value)


class MatchKind(StrEnum):
    SYMBOL_EXACT = "SYMBOL_EXACT"
    ALIAS_EXACT = "ALIAS_EXACT"
    PROVIDER_SYMBOL_EXACT = "PROVIDER_SYMBOL_EXACT"
    SYMBOL_PREFIX = "SYMBOL_PREFIX"
    NAME_EXACT = "NAME_EXACT"
    NAME_PREFIX = "NAME_PREFIX"
    ALIAS_PREFIX = "ALIAS_PREFIX"
    SYMBOL_FUZZY = "SYMBOL_FUZZY"
    NAME_FUZZY = "NAME_FUZZY"
    NAME_CONTAINS = "NAME_CONTAINS"


BASE_SCORES: dict[MatchKind, int] = {
    MatchKind.SYMBOL_EXACT: 1000,
    MatchKind.ALIAS_EXACT: 950,
    MatchKind.PROVIDER_SYMBOL_EXACT: 900,
    MatchKind.SYMBOL_PREFIX: 850,
    MatchKind.NAME_EXACT: 800,
    MatchKind.NAME_PREFIX: 700,
    MatchKind.ALIAS_PREFIX: 600,
    MatchKind.SYMBOL_FUZZY: 500,
    MatchKind.NAME_FUZZY: 400,
    MatchKind.NAME_CONTAINS: 300,
}
_STRONG = 600


@dataclass(frozen=True)
class SearchFilters:
    instrument_types: frozenset[InstrumentType] | None = None
    market_mic: str | None = None
    country: str | None = None
    status: LifecycleStatus | None = None
    include_inactive: bool = False
    include_test: bool = False


@dataclass(frozen=True)
class SearchHit:
    instrument_id: uuid.UUID
    primary_symbol: str
    display_name: str
    instrument_type: str
    market_mic: str | None
    country_code: str | None
    lifecycle_status: str
    provider_count: int
    test_instrument: bool
    kind: MatchKind
    score: int


def score_hit(
    kind: MatchKind,
    *,
    lifecycle_status: str,
    test_instrument: bool,
    instrument_type: str,
    provider_count: int,
    market_mic: str | None,
    requested_mic: str | None,
    include_inactive: bool,
) -> int:
    score = BASE_SCORES[kind]
    if lifecycle_status == LifecycleStatus.ACTIVE.value:
        score += 50
    elif not include_inactive:
        score -= 200
    if provider_count > 0:
        score += 20
    if requested_mic and market_mic == requested_mic:
        score += 10
    if test_instrument:
        score -= 100
    if instrument_type == InstrumentType.UNKNOWN.value:
        score -= 50
    return score


def _order_key(hit: SearchHit) -> tuple[int, int, str, str, str]:
    active = 1 if hit.lifecycle_status == LifecycleStatus.ACTIVE.value else 0
    return (-hit.score, -active, hit.primary_symbol, hit.market_mic or "", str(hit.instrument_id))


async def rebuild_search_index(session: AsyncSession, *, now: datetime) -> int:
    """Rebuild both projection tables from canonical state in the caller's transaction.
    Returns the number of documents written."""

    await session.execute(delete(InstrumentSearchAlias))
    await session.execute(delete(InstrumentSearchDocument))

    provider_counts: dict[uuid.UUID, int] = {
        instrument_id: count
        for instrument_id, count in (
            await session.execute(
                select(ProviderInstrument.instrument_id, func.count()).group_by(
                    ProviderInstrument.instrument_id
                )
            )
        ).tuples()
    }
    listing = {
        alias.instrument_id: alias
        for alias in (
            await session.execute(
                select(InstrumentAlias).where(
                    InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
                    InstrumentAlias.valid_to.is_(None),
                )
            )
        )
        .scalars()
        .all()
    }
    venues = {v.venue_id: v for v in (await session.execute(select(Venue))).scalars().all()}

    documents = 0
    for instrument in (await session.execute(select(Instrument))).scalars().all():
        primary = listing.get(instrument.instrument_id)
        symbol = primary.alias_value if primary else instrument.display_symbol
        venue = venues.get(instrument.primary_venue_id) if instrument.primary_venue_id else None
        session.add(
            InstrumentSearchDocument(
                instrument_id=instrument.instrument_id,
                primary_symbol=symbol,
                normalized_symbol=normalize_symbol_text(symbol),
                display_name=instrument.display_name,
                normalized_name=normalize_name_text(instrument.display_name),
                instrument_type=instrument.instrument_type,
                market_mic=venue.mic if venue else None,
                country_code=venue.country_code if venue else None,
                lifecycle_status=instrument.lifecycle_status,
                provider_count=int(provider_counts.get(instrument.instrument_id, 0)),
                test_instrument=instrument.test_instrument,
                updated_at=now,
            )
        )
        documents += 1

    seen: set[tuple[uuid.UUID, str, str]] = set()
    for alias in (await session.execute(select(InstrumentAlias))).scalars().all():
        normalized = normalize_symbol_text(alias.alias_value)
        key = (alias.instrument_id, normalized, alias.alias_type)
        if not normalized or key in seen:
            continue
        seen.add(key)
        session.add(
            InstrumentSearchAlias(
                instrument_id=alias.instrument_id,
                normalized_alias=normalized,
                alias_type=alias.alias_type,
            )
        )
    await session.flush()
    return documents


_DOC_COLUMNS = (
    "d.instrument_id, d.primary_symbol, d.display_name, d.instrument_type, d.market_mic, "
    "d.country_code, d.lifecycle_status, d.provider_count, d.test_instrument"
)


class InstrumentSearchService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def master_as_of(self) -> datetime | None:
        return (
            await self._session.execute(select(func.max(InstrumentSearchDocument.updated_at)))
        ).scalar_one_or_none()

    async def search(
        self, query: str, filters: SearchFilters | None = None, limit: int = DEFAULT_LIMIT
    ) -> list[SearchHit]:
        filters = filters or SearchFilters()
        limit = max(1, min(limit, MAX_LIMIT))
        # control characters (NUL is rejected by PostgreSQL text) carry no search meaning
        query = _CONTROL.sub("", query).strip()[:MAX_QUERY_CHARS]
        symbol_q = normalize_symbol_text(query)
        name_q = normalize_name_text(query)
        if not symbol_q and not name_q:
            return []

        where, params = self._filter_sql(filters)
        hits: dict[uuid.UUID, SearchHit] = {}

        await self._stage_exact(symbol_q, where, params, filters, hits)
        await self._stage_prefix(symbol_q, name_q, where, params, filters, hits)
        strong = sum(1 for h in hits.values() if h.score >= _STRONG)
        if strong < limit:
            await self._stage_fuzzy(symbol_q, name_q, where, params, filters, hits)

        return sorted(hits.values(), key=_order_key)[:limit]

    # -- filters ---------------------------------------------------------------------
    @staticmethod
    def _filter_sql(filters: SearchFilters) -> tuple[str, dict[str, object]]:
        clauses: list[str] = []
        params: dict[str, object] = {}
        if filters.instrument_types:
            clauses.append("d.instrument_type = ANY(:types)")
            params["types"] = sorted(t.value for t in filters.instrument_types)
        if filters.market_mic:
            clauses.append("d.market_mic = :mic")
            params["mic"] = filters.market_mic
        if filters.country:
            clauses.append("d.country_code = :country")
            params["country"] = filters.country.upper()
        if filters.status:
            clauses.append("d.lifecycle_status = :status")
            params["status"] = filters.status.value
        elif not filters.include_inactive:
            clauses.append("d.lifecycle_status = 'ACTIVE'")
        if not filters.include_test:
            clauses.append("NOT d.test_instrument")  # test issues are hidden by default
        return ("".join(f" AND {c}" for c in clauses), params)

    # -- stages ----------------------------------------------------------------------
    async def _run(self, sql: str, params: dict[str, object]) -> list[tuple[SearchHit, str | None]]:
        rows = (await self._session.execute(text(sql), params)).mappings().all()
        out: list[tuple[SearchHit, str | None]] = []
        for row in rows:
            out.append(
                (
                    SearchHit(
                        instrument_id=row["instrument_id"],
                        primary_symbol=row["primary_symbol"],
                        display_name=row["display_name"],
                        instrument_type=row["instrument_type"],
                        market_mic=row["market_mic"],
                        country_code=row["country_code"],
                        lifecycle_status=row["lifecycle_status"],
                        provider_count=row["provider_count"],
                        test_instrument=row["test_instrument"],
                        kind=MatchKind.SYMBOL_EXACT,
                        score=0,
                    ),
                    row.get("alias_type"),
                )
            )
        return out

    def _add(
        self,
        hits: dict[uuid.UUID, SearchHit],
        base: SearchHit,
        kind: MatchKind,
        filters: SearchFilters,
    ) -> None:
        score = score_hit(
            kind,
            lifecycle_status=base.lifecycle_status,
            test_instrument=base.test_instrument,
            instrument_type=base.instrument_type,
            provider_count=base.provider_count,
            market_mic=base.market_mic,
            requested_mic=filters.market_mic,
            include_inactive=filters.include_inactive or filters.status is not None,
        )
        current = hits.get(base.instrument_id)
        if current is None or score > current.score:
            hits[base.instrument_id] = SearchHit(
                **{**base.__dict__, "kind": kind, "score": score}  # type: ignore[arg-type]
            )

    async def _stage_exact(
        self,
        symbol_q: str,
        where: str,
        params: dict[str, object],
        filters: SearchFilters,
        hits: dict[uuid.UUID, SearchHit],
    ) -> None:
        if not symbol_q:
            return
        p = {**params, "q": symbol_q, "cap": _CANDIDATE_CAP}
        for hit, _ in await self._run(
            f"SELECT {_DOC_COLUMNS} FROM instrument_search_documents d "
            f"WHERE d.normalized_symbol = :q{where} LIMIT :cap",
            p,
        ):
            self._add(hits, hit, MatchKind.SYMBOL_EXACT, filters)
        for hit, alias_type in await self._run(
            f"SELECT {_DOC_COLUMNS}, a.alias_type FROM instrument_search_aliases a "
            f"JOIN instrument_search_documents d USING (instrument_id) "
            f"WHERE a.normalized_alias = :q{where} LIMIT :cap",
            p,
        ):
            kind = (
                MatchKind.PROVIDER_SYMBOL_EXACT
                if alias_type == AliasType.PROVIDER_SYMBOL.value
                else MatchKind.ALIAS_EXACT
            )
            self._add(hits, hit, kind, filters)

    async def _stage_prefix(
        self,
        symbol_q: str,
        name_q: str,
        where: str,
        params: dict[str, object],
        filters: SearchFilters,
        hits: dict[uuid.UUID, SearchHit],
    ) -> None:
        cap = {"cap": _CANDIDATE_CAP}
        if symbol_q:
            p = {**params, **cap, "prefix": _like_prefix(symbol_q)}
            for hit, _ in await self._run(
                f"SELECT {_DOC_COLUMNS} FROM instrument_search_documents d "
                f"WHERE d.normalized_symbol LIKE :prefix ESCAPE '\\'{where} "
                "ORDER BY d.normalized_symbol LIMIT :cap",
                p,
            ):
                self._add(hits, hit, MatchKind.SYMBOL_PREFIX, filters)
            for hit, _ in await self._run(
                f"SELECT {_DOC_COLUMNS}, a.alias_type FROM instrument_search_aliases a "
                f"JOIN instrument_search_documents d USING (instrument_id) "
                f"WHERE a.normalized_alias LIKE :prefix ESCAPE '\\'{where} LIMIT :cap",
                p,
            ):
                self._add(hits, hit, MatchKind.ALIAS_PREFIX, filters)
        if name_q:
            p = {**params, **cap, "q": name_q, "prefix": _like_prefix(name_q)}
            for hit, _ in await self._run(
                f"SELECT {_DOC_COLUMNS} FROM instrument_search_documents d "
                f"WHERE d.normalized_name LIKE :prefix ESCAPE '\\'{where} "
                "ORDER BY d.normalized_name LIMIT :cap",
                p,
            ):
                exact = normalize_name_text(hit.display_name) == name_q
                self._add(
                    hits, hit, MatchKind.NAME_EXACT if exact else MatchKind.NAME_PREFIX, filters
                )

    async def _stage_fuzzy(
        self,
        symbol_q: str,
        name_q: str,
        where: str,
        params: dict[str, object],
        filters: SearchFilters,
        hits: dict[uuid.UUID, SearchHit],
    ) -> None:
        cap = {"cap": _CANDIDATE_CAP}
        if len(symbol_q) >= 2:
            await self._session.execute(
                text("SELECT set_config('pg_trgm.similarity_threshold', :t, true)"),
                {"t": str(SYMBOL_TRIGRAM_THRESHOLD)},
            )
            for hit, _ in await self._run(
                f"SELECT {_DOC_COLUMNS} FROM instrument_search_documents d "
                f"WHERE d.normalized_symbol % :q{where} "
                "ORDER BY similarity(d.normalized_symbol, :q) DESC LIMIT :cap",
                {**params, **cap, "q": symbol_q},
            ):
                self._add(hits, hit, MatchKind.SYMBOL_FUZZY, filters)
        if len(name_q) >= 3:
            await self._session.execute(
                text("SELECT set_config('pg_trgm.word_similarity_threshold', :t, true)"),
                {"t": str(NAME_WORD_SIMILARITY_THRESHOLD)},
            )
            for hit, _ in await self._run(
                f"SELECT {_DOC_COLUMNS} FROM instrument_search_documents d "
                f"WHERE :q <% d.normalized_name{where} "
                "ORDER BY word_similarity(:q, d.normalized_name) DESC LIMIT :cap",
                {**params, **cap, "q": name_q},
            ):
                self._add(hits, hit, MatchKind.NAME_FUZZY, filters)
            for hit, _ in await self._run(
                f"SELECT {_DOC_COLUMNS} FROM instrument_search_documents d "
                f"WHERE d.normalized_name LIKE :contains ESCAPE '\\'{where} LIMIT :cap",
                {**params, **cap, "contains": "%" + _escape_like(name_q) + "%"},
            ):
                self._add(hits, hit, MatchKind.NAME_CONTAINS, filters)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like_prefix(value: str) -> str:
    return _escape_like(value) + "%"


__all__ = [
    "BASE_SCORES",
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "MAX_QUERY_CHARS",
    "InstrumentSearchService",
    "MatchKind",
    "SearchFilters",
    "SearchHit",
    "normalize_name_text",
    "normalize_symbol_text",
    "rebuild_search_index",
    "score_hit",
]
