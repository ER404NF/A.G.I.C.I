"""M8 normalization on real PostgreSQL: point-in-time supersession from real filing times."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from trading_platform.fundamentals.ingestion.jobs import ingest_companyfacts, ingest_submissions
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import (
    NormalizationRunRow,
    NormalizedFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.normalization.pointintime import QueryMode
from trading_platform.fundamentals.normalization.service import normalize_issuer, value_as_of

ACC_Q1, ACC_Q2, ACC_K = "0000320193-26-000010", "0000320193-26-000020", "0000320193-27-000005"
ACCEPTED = {
    ACC_Q1: datetime(2026, 5, 5, 20, 0, tzinfo=UTC),
    ACC_Q2: datetime(2026, 8, 5, 20, 0, tzinfo=UTC),
    ACC_K: datetime(2027, 2, 20, 21, 0, tzinfo=UTC),
}
FORMS = {ACC_Q1: "10-Q", ACC_Q2: "10-Q", ACC_K: "10-K"}
SEEN_AFTER = timedelta(seconds=30)  # we observe each filing moments after the regulator stamps it
URL = "https://data.sec.gov/submissions/CIK0000320193.json"
Q1_END, Q2_END = "2026-03-31", "2026-06-30"


def submissions_up_to(accessions: list[str]) -> bytes:
    return json.dumps(
        {
            "cik": "320193",
            "name": "Apple Inc.",
            "filings": {
                "recent": {
                    "accessionNumber": accessions,
                    "filingDate": [ACCEPTED[a].date().isoformat() for a in accessions],
                    "acceptanceDateTime": [
                        ACCEPTED[a].isoformat().replace("+00:00", ".000Z") for a in accessions
                    ],
                    "form": [FORMS[a] for a in accessions],
                    "primaryDocument": [f"{a}.htm" for a in accessions],
                }
            },
        }
    ).encode()


def entry(accn: str, val: str, end: str, start: str | None = "2026-01-01") -> dict:  # type: ignore[type-arg]
    body = {"end": end, "val": json.loads(val), "accn": accn, "form": FORMS[accn], "filed": "x"}
    body["filed"] = ACCEPTED[accn].date().isoformat()
    if start is not None:
        body["start"] = start
    return body


def facts_payload() -> bytes:
    def concept(name: str, unit: str, entries: list[dict]) -> dict:  # type: ignore[type-arg]
        return {name: {"label": name, "units": {unit: entries}}}

    us_gaap = {
        **concept(
            "Revenues",
            "USD",
            [
                entry(ACC_Q1, "100", Q1_END),  # Q1 as first filed
                entry(ACC_Q2, "210", Q2_END),  # six-month year-to-date, no three-month fact
                entry(ACC_K, "95", Q1_END),  # Q1 restated as a comparative in the 10-K
            ],
        ),
        **concept("Assets", "USD", [entry(ACC_Q2, "5000", Q2_END, start=None)]),
    }
    return json.dumps(
        {
            "cik": 320193,
            "facts": {
                "us-gaap": us_gaap,
                "aapl": concept("AppleSpecificMeasure", "USD", [entry(ACC_Q2, "7", Q2_END)]),
            },
        }
    ).encode()


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def load_world(factory, store):  # type: ignore[no-untyped-def]
    """Filings are observed as they happen (a live watcher), then the facts are ingested."""

    order = [ACC_Q1, ACC_Q2, ACC_K]
    for i in range(len(order)):
        async with factory() as session:
            result = await ingest_submissions(
                session,
                store,
                content=submissions_up_to(order[: i + 1]),
                source_url=URL,
                retrieved_at=ACCEPTED[order[i]] + SEEN_AFTER,
            )
            await session.commit()
    async with factory() as session:
        await ingest_companyfacts(
            session,
            store,
            content=facts_payload(),
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
            retrieved_at=datetime(2027, 3, 1, tzinfo=UTC),
            issuer_name="Apple Inc.",
        )
        await session.commit()
    return result.issuer_id


async def test_first_observed_at_is_when_we_saw_each_filing(factory, store) -> None:  # type: ignore[no-untyped-def]
    await load_world(factory, store)
    async with factory() as session:
        rows = (await session.execute(select(RegulatoryFiling))).scalars().all()
    seen = {r.source_filing_id: r.first_observed_at for r in rows}
    assert seen == {a: ACCEPTED[a] + SEEN_AFTER for a in ACCEPTED}


async def test_a_restatement_supersedes_only_from_its_own_knowledge_time(factory, store) -> None:  # type: ignore[no-untyped-def]
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        run = await normalize_issuer(session, issuer_id, now=datetime(2027, 3, 2, tzinfo=UTC))
        await session.commit()
    assert run.unanchored == 0 and run.excluded == {"CUSTOM_TAG_REVIEW": 1}

    async with factory() as session:
        rows = {
            r.value: r
            for r in (
                await session.execute(
                    select(NormalizedFinancialFactRow).where(
                        NormalizedFinancialFactRow.canonical_metric == "revenue",
                        NormalizedFinancialFactRow.period_end == date(2026, 3, 31),
                    )
                )
            )
            .scalars()
            .all()
        }
    original, restated = rows[Decimal(100)], rows[Decimal(95)]
    assert original.status == "SUPERSEDED" and restated.status == "NORMALIZED"
    assert original.knowledge_start == ACCEPTED[ACC_Q1] + SEEN_AFTER
    assert original.knowledge_end == restated.knowledge_start == ACCEPTED[ACC_K] + SEEN_AFTER
    assert restated.knowledge_end is None and "AMENDED_FILING" not in restated.flags


async def test_as_of_queries_never_leak_a_later_restatement_backwards(factory, store) -> None:  # type: ignore[no-untyped-def]
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        await normalize_issuer(session, issuer_id, now=datetime(2027, 3, 2, tzinfo=UTC))
        await session.commit()

    async def value(mode: QueryMode, as_of: datetime | None = None):  # type: ignore[no-untyped-def]
        async with factory() as session:
            row = await value_as_of(
                session,
                issuer_id,
                metric="revenue",
                unit="USD",
                mode=mode,
                period_end=date(2026, 3, 31),
                as_of=as_of,
            )
        return None if row is None else row.value

    before_anything = ACCEPTED[ACC_Q1]  # accepted, but we had not observed it yet
    assert await value(QueryMode.AS_FILED_AT, before_anything) is None
    assert await value(QueryMode.AS_FILED_AT, datetime(2026, 9, 1, tzinfo=UTC)) == Decimal(100)
    just_before_k = ACCEPTED[ACC_K] + SEEN_AFTER - timedelta(seconds=1)
    assert await value(QueryMode.AS_FILED_AT, just_before_k) == Decimal(100)
    assert await value(QueryMode.AS_FILED_AT, ACCEPTED[ACC_K] + SEEN_AFTER) == Decimal(95)
    assert await value(QueryMode.ORIGINAL_ONLY) == Decimal(100)
    assert await value(QueryMode.LATEST_KNOWN) == Decimal(95)


async def test_a_missing_quarter_is_derived_with_both_operands_traceable(factory, store) -> None:  # type: ignore[no-untyped-def]
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        await normalize_issuer(session, issuer_id, now=datetime(2027, 3, 2, tzinfo=UTC))
        await session.commit()
        derived = (
            await session.execute(
                select(NormalizedFinancialFactRow).where(
                    NormalizedFinancialFactRow.value_origin == "DERIVED"
                )
            )
        ).scalar_one()
        ytd = (
            await session.execute(
                select(NormalizedFinancialFactRow).where(
                    NormalizedFinancialFactRow.period_semantics == "YTD_2Q"
                )
            )
        ).scalar_one()
    assert derived.status == "DERIVED" and derived.value == Decimal(
        110
    )  # 210 - 100, as first filed
    assert (derived.period_start, derived.period_end) == (date(2026, 4, 1), date(2026, 6, 30))
    assert derived.formula == "YTD_2Q - Q1" and len(derived.source_fact_ids) == 2
    assert derived.knowledge_start == ACCEPTED[ACC_Q2] + SEEN_AFTER  # when both were known
    assert derived.flags == ["DERIVED_QUARTER"]
    assert ytd.value == Decimal(210) and ytd.value_origin == "REPORTED"  # the filed value untouched


async def test_rerunning_changes_nothing_and_is_audited(factory, store) -> None:  # type: ignore[no-untyped-def]
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        first = await normalize_issuer(session, issuer_id, now=datetime(2027, 3, 2, tzinfo=UTC))
        await session.commit()
    async with factory() as session:
        again = await normalize_issuer(session, issuer_id, now=datetime(2027, 3, 3, tzinfo=UTC))
        await session.commit()
        total = (
            await session.execute(select(func.count()).select_from(NormalizedFinancialFactRow))
        ).scalar_one()
        runs = (await session.execute(select(NormalizationRunRow))).scalars().all()
    assert first.facts_inserted == total and again.facts_inserted == 0
    assert again.superseded == first.superseded == 1
    assert len(runs) == 2 and runs[0].mapping_version == "us-gaap-map-v1"
    assert runs[0].summary["excluded"] == {"CUSTOM_TAG_REVIEW": 1}


async def test_facts_without_filing_metadata_are_reported_unanchored_not_normalized(  # type: ignore[no-untyped-def]
    factory, store
) -> None:
    # facts arrive, but the submissions were never ingested for this accession
    async with factory() as session:
        await ingest_submissions(
            session,
            store,
            content=submissions_up_to([ACC_Q1]),
            source_url=URL,
            retrieved_at=ACCEPTED[ACC_Q1] + SEEN_AFTER,
        )
        await ingest_companyfacts(
            session,
            store,
            content=facts_payload(),
            source_url="u",
            retrieved_at=datetime(2027, 3, 1, tzinfo=UTC),
            issuer_name="Apple Inc.",
        )
        await session.commit()
        issuer_id = (await session.execute(select(RegulatoryFiling.issuer_id))).scalars().first()
        assert issuer_id is not None
        run = await normalize_issuer(session, issuer_id, now=datetime(2027, 3, 2, tzinfo=UTC))
        await session.commit()
        stored = (
            (await session.execute(select(NormalizedFinancialFactRow.canonical_metric).distinct()))
            .scalars()
            .all()
        )
    assert run.unanchored == 4  # ACC_Q2: revenue, assets, custom tag; ACC_K: revenue
    assert run.excluded == {}  # unanchored facts are not even assessed
    assert stored == ["revenue"]  # only the Q1 fact, whose filing time is known
