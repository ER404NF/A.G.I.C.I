"""M8.108: the performance targets, measured on a ten-year synthetic issuer over real PostgreSQL.

Opt-in (timings are not a unit test): ``RUN_M8_PERF=1``. It writes
``docs/evidence/m08-performance.json`` and fails if a target is missed on this machine.
"""

from __future__ import annotations

import json
import os
import platform
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_api_postgres import api  # noqa: F401  (a fixture)
from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.ingestion import repository
from trading_platform.fundamentals.models import RegulatoryFiling
from trading_platform.fundamentals.normalization.pointintime import QueryMode
from trading_platform.fundamentals.normalization.service import normalize_issuer, value_as_of
from trading_platform.fundamentals.statements import assemble_statements

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_M8_PERF") != "1", reason="opt-in benchmark: set RUN_M8_PERF=1"
)

REPORT = Path(__file__).resolve().parents[4] / "docs" / "evidence" / "m08-performance.json"
CONCEPTS = (
    ("Revenues", "USD", True),
    ("CostOfRevenue", "USD", True),
    ("GrossProfit", "USD", True),
    ("OperatingIncomeLoss", "USD", True),
    ("NetIncomeLoss", "USD", True),
    ("EarningsPerShareBasic", "USD/shares", True),
    ("NetCashProvidedByUsedInOperatingActivities", "USD", True),
    ("Assets", "USD", False),
    ("Liabilities", "USD", False),
    ("StockholdersEquity", "USD", False),
    ("CashAndCashEquivalentsAtCarryingValue", "USD", False),
)
YEARS = 10


def p95(values: list[float]) -> float:
    return sorted(values)[max(0, int(len(values) * 0.95) - 1)]


async def build(factory: Factory) -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as session:
        issuer_id = await repository.ensure_sec_issuer(session, "0000000042", "Perf Corp")
        facts: list[RawFinancialFact] = []
        last = uuid.uuid4()
        for year in range(2016, 2016 + YEARS):
            for quarter in range(4):
                end = date(year, 3 * quarter + 3, 28)
                start = date(year, 3 * quarter + 1, 1)
                accession = f"0000000042-{year % 100:02d}-{quarter + 1:06d}"
                accepted = datetime(year, 3 * quarter + 3, 28, 20, tzinfo=UTC) + timedelta(days=40)
                last = uuid.uuid4()
                session.add(
                    RegulatoryFiling(
                        filing_id=last,
                        issuer_id=issuer_id,
                        source="SEC",
                        source_filing_id=accession,
                        form_type="10-Q",
                        filed_date=accepted.date(),
                        accepted_at=accepted,
                        first_observed_at=accepted,
                        report_period_end=end,
                    )
                )
                for concept, unit, duration in CONCEPTS:
                    facts.append(
                        RawFinancialFact(
                            source_fact_id=uuid.uuid4(),
                            cik="0000000042",
                            accession=accession,
                            taxonomy="us-gaap",
                            concept=concept,
                            label=concept,
                            value_decimal=Decimal(1000 + year + quarter),
                            value_text=None,
                            unit=unit,
                            start_date=start if duration else None,
                            end_date=end if duration else None,
                            instant_date=None if duration else end,
                            form="10-Q",
                            filed_date=accepted.date(),
                        )
                    )
        await session.flush()
        await repository.insert_raw_facts(session, issuer_id, facts, raw_artifact_id=None)
        await session.commit()
    return issuer_id, last


async def timed[T](work: Callable[[], Awaitable[T]]) -> tuple[T, float]:
    started = time.perf_counter()
    result = await work()
    return result, (time.perf_counter() - started) * 1000


async def test_the_targets_hold_for_a_ten_year_issuer(
    api: TestClient,  # noqa: F811
    factory: Factory,  # noqa: F811
) -> None:
    issuer_id, filing_id = await build(factory)
    now = datetime(2027, 1, 1, tzinfo=UTC)

    cpu = time.process_time()
    async with factory() as session:
        run = await normalize_issuer(session, issuer_id, now=now)
        await session.commit()
    normalize_cpu_s = time.process_time() - cpu
    assert run.facts_total >= YEARS * 4 * len(CONCEPTS)

    def get(url: str) -> float:
        started = time.perf_counter()
        response = api.get(url)
        assert response.status_code == 200, response.text
        return (time.perf_counter() - started) * 1000

    with api:
        base = f"/api/v1/issuers/{issuer_id}"
        fundamentals = [get(f"{base}/fundamentals?period=quarterly") for _ in range(40)]
        filings = [get(f"{base}/filings?limit=40") for _ in range(40)]

    async with factory() as session:
        _, assembly_ms = await timed(lambda: assemble_statements(session, filing_id))
        await session.commit()
    async with factory() as session:
        point = [
            (
                await timed(
                    lambda: value_as_of(
                        session,
                        issuer_id=issuer_id,
                        metric="revenue",
                        unit="USD",
                        period_end=date(2020, 3, 28),
                        mode=QueryMode.AS_FILED_AT,
                        as_of=now,
                    )
                )
            )[1]
            for _ in range(30)
        ]

    measured = {
        "cached_fundamentals_api_p95_ms": (p95(fundamentals), 200),
        "cached_filing_list_p95_ms": (p95(filings), 200),
        "statement_assembly_ms": (assembly_ms, 100),
        "point_in_time_query_p95_ms": (p95(point), 300),
        "ten_years_filing_metadata_ms": (max(filings), 500),
        "normalization_cpu_s": (normalize_cpu_s, 5),
    }
    REPORT.write_text(
        json.dumps(
            {
                "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "machine": f"{platform.system()} {platform.release()}, {platform.processor()}",
                "data": f"{YEARS} years, {YEARS * 4} filings, {len(CONCEPTS)} facts each",
                "note": "API timings are in-process (TestClient): no network, no browser",
                "results": {
                    name: {"measured": round(value, 2), "target": target, "met": value < target}
                    for name, (value, target) in measured.items()
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    missed = {k: v for k, (v, target) in measured.items() if v >= target}
    assert not missed, missed
