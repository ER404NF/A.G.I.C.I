"""Search projection + ranking against a real PostgreSQL (M3.11), including the golden set
(M3.11.9), wildcard/injection safety and rebuildability."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments.enums import AliasType, InstrumentType, LifecycleStatus
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentSearchAlias,
    InstrumentSearchDocument,
    Venue,
)
from trading_platform.instruments.search import (
    InstrumentSearchService,
    SearchFilters,
    normalize_symbol_text,
    rebuild_search_index,
)

GOLDEN = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "instrument_search_golden.json").read_text(
        encoding="utf-8"
    )
)
NOW = datetime(2026, 9, 21, 9, 0, tzinfo=UTC)


def _label(symbol: str, mic: str | None) -> str:
    return f"{symbol}@{mic or '-'}"


async def _seed(factory: Factory) -> None:
    async with factory() as session:
        venues: dict[str, uuid.UUID] = {}
        for row in GOLDEN["corpus"]:
            mic = row["mic"]
            if mic and mic not in venues:
                venue = Venue(
                    mic=mic,
                    name=mic,
                    country_code=row.get("country"),
                    lifecycle_status="ACTIVE",
                    source_id="test",
                    source_observed_at=NOW,
                )
                session.add(venue)
                await session.flush()
                venues[mic] = venue.venue_id
        for row in GOLDEN["corpus"]:
            venue_id = venues.get(row["mic"]) if row["mic"] else None
            instrument = Instrument(
                instrument_type=InstrumentType(row["type"]).value,
                display_symbol=row["symbol"],
                display_name=row["name"],
                primary_venue_id=venue_id,
                lifecycle_status=row.get("status", LifecycleStatus.ACTIVE.value),
                test_instrument=row.get("test", False),
                classification_source="test",
                classification_confidence=1,
            )
            session.add(instrument)
            await session.flush()
            session.add(
                InstrumentAlias(
                    instrument_id=instrument.instrument_id,
                    alias_type=AliasType.LISTING_SYMBOL.value,
                    alias_value=row["symbol"],
                    normalized_alias=normalize_symbol_text(row["symbol"]),
                    venue_id=venue_id,
                    source_id="test",
                    is_primary=True,
                )
            )
            for alias_type, value in row.get("aliases", []):
                session.add(
                    InstrumentAlias(
                        instrument_id=instrument.instrument_id,
                        alias_type=alias_type,
                        alias_value=value,
                        normalized_alias=normalize_symbol_text(value),
                        venue_id=venue_id,
                        source_id="test",
                    )
                )
        await session.flush()
        await rebuild_search_index(session, now=NOW)
        await session.commit()


async def _labels(
    factory: Factory,
    query: str,
    *,
    include_inactive: bool = False,
    include_test: bool = False,
    limit: int = 20,
) -> list[str]:
    async with factory() as session:
        hits = await InstrumentSearchService(session).search(
            query,
            SearchFilters(include_inactive=include_inactive, include_test=include_test),
            limit,
        )
    return [_label(h.primary_symbol, h.market_mic) for h in hits]


def _cases() -> list[dict[str, Any]]:
    cases = list(GOLDEN["queries"])
    covered = {c["q"].strip().upper() for c in cases if "expect_top" in c}
    for row in GOLDEN["corpus"]:
        if row.get("status") or row.get("test") or row["symbol"] in covered:
            continue
        if row["symbol"] == "DUP":
            continue
        cases.append(
            {
                "q": row["symbol"],
                "expect_top": _label(row["symbol"], row["mic"]),
                "group": "exact",
                "generated": True,
            }
        )
    return cases


def test_golden_set_has_at_least_100_hand_defined_or_generated_queries() -> None:
    assert len(_cases()) >= 100


async def test_golden_set_meets_the_quality_gates(factory: Factory) -> None:
    await _seed(factory)
    failures: dict[str, list[str]] = {}
    totals: dict[str, int] = {}
    for case in _cases():
        group = case["group"]
        totals[group] = totals.get(group, 0) + 1
        got = await _labels(
            factory,
            case["q"],
            include_inactive=case.get("include_inactive", False),
            include_test=case.get("include_test", False),
        )
        ok = True
        if "expect_top" in case:
            ok = bool(got) and got[0] == case["expect_top"]
        if "expect_in_top5" in case:
            ok = ok and any(label in got[:5] for label in case["expect_in_top5"])
        if "expect_all_in_top5" in case:
            ok = ok and all(label in got[:5] for label in case["expect_all_in_top5"])
        if "expect_absent" in case:
            ok = ok and not any(label in got for label in case["expect_absent"])
        if not ok:
            failures.setdefault(group, []).append(f"{case['q']!r} -> {got[:5]}")

    def rate(group: str) -> float:
        return 1 - len(failures.get(group, [])) / totals[group]

    # M3.11.9 gates
    assert rate("exact") == 1.0, failures.get("exact")
    assert rate("punctuation") == 1.0, failures.get("punctuation")
    assert rate("turkish") == 1.0, failures.get("turkish")
    assert rate("name") >= 0.98, failures.get("name")
    # every other group is tracked, not silently ignored
    assert not failures.get("inactive"), failures
    assert not failures.get("test"), failures  # test issues hidden by default (M3 test 006/072)
    assert not failures.get("ambiguous"), failures
    assert not failures.get("crypto"), failures
    assert not failures.get("fx"), failures
    assert not failures.get("bond"), failures
    assert not failures.get("prefix"), failures
    assert not failures.get("funds"), failures
    assert not failures.get("misspelling"), failures


async def test_symbol_on_two_markets_returns_both_with_market_labels(factory: Factory) -> None:
    await _seed(factory)
    labels = await _labels(factory, "DUP")
    assert set(labels[:2]) == {"DUP@XNYS", "DUP@XNAS"}


async def test_default_excludes_inactive_and_test_instruments_rank_lower(
    factory: Factory,
) -> None:
    await _seed(factory)
    assert "OLDCO@XNYS" not in await _labels(factory, "OLDCO")
    assert (await _labels(factory, "OLDCO", include_inactive=True))[0] == "OLDCO@XNYS"


async def test_filters_and_limits(factory: Factory) -> None:
    await _seed(factory)
    async with factory() as session:
        service = InstrumentSearchService(session)
        only_tr = await service.search("a", SearchFilters(country="TR"), 100)
        assert only_tr and all(h.country_code == "TR" for h in only_tr)
        only_etf = await service.search(
            "spdr", SearchFilters(instrument_types=frozenset({InstrumentType.ETF})), 100
        )
        assert only_etf and all(h.instrument_type == "ETF" for h in only_etf)
        on_arca = await service.search("spdr", SearchFilters(market_mic="ARCX"), 100)
        assert on_arca and all(h.market_mic == "ARCX" for h in on_arca)
        assert len(await service.search("a", SearchFilters(), 3)) <= 3
        assert len(await service.search("a", SearchFilters(), 10_000)) <= 100  # hard maximum


@pytest.mark.parametrize(
    "hostile",
    [
        "'; DROP TABLE instruments; --",
        "%",
        "_",
        "%%%",
        "\\",
        "a" * 5000,
        "AAPL' OR '1'='1",
        "\x00",
    ],
)
async def test_hostile_queries_are_harmless(factory: Factory, hostile: str) -> None:
    await _seed(factory)
    try:
        labels = await _labels(factory, hostile)
    except Exception as exc:  # pragma: no cover - the failure being tested for
        pytest.fail(f"search raised {type(exc).__name__}: {exc}")
    assert isinstance(labels, list)
    # wildcard-only queries must not degrade to "match everything"
    if hostile.strip("%_\\") == "":
        assert labels == []
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() > 0


async def test_projection_is_rebuildable_and_idempotent(factory: Factory) -> None:
    await _seed(factory)
    async with factory() as session:
        before = (
            await session.execute(select(func.count()).select_from(InstrumentSearchDocument))
        ).scalar_one()
        await rebuild_search_index(session, now=NOW)
        await rebuild_search_index(session, now=NOW)
        await session.commit()
        after = (
            await session.execute(select(func.count()).select_from(InstrumentSearchDocument))
        ).scalar_one()
        aliases = (
            await session.execute(select(func.count()).select_from(InstrumentSearchAlias))
        ).scalar_one()
    assert before == after == len(GOLDEN["corpus"])
    assert aliases >= len(GOLDEN["corpus"])
    async with factory() as session:
        assert await InstrumentSearchService(session).master_as_of() == NOW
