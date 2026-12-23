"""Statement assembly (M8.36): one filing's normalized facts laid out as statements.

A line is a normalized fact and nothing else: no value is computed, filled in or re-signed here.
Company facts do not carry the order the filer printed, so lines follow the canonical order of the
metric dictionary. Every line points at the raw fact it came from.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.models import (
    FinancialStatementRow,
    NormalizedFinancialFactRow,
    RawFinancialFactRow,
    RegulatoryFiling,
    StatementLineRow,
)
from trading_platform.fundamentals.queries import filing_facts

INCOME = (
    "revenue",
    "cost_of_revenue",
    "gross_profit",
    "operating_income",
    "net_income",
    "basic_eps",
    "diluted_eps",
    "weighted_average_diluted_shares",
)
BALANCE_SHEET = (
    "cash_and_equivalents",
    "accounts_receivable",
    "inventory",
    "current_assets",
    "total_assets",
    "current_liabilities",
    "total_liabilities",
    "stockholders_equity",
)
CASH_FLOW = ("operating_cash_flow", "capital_expenditures", "free_cash_flow_derived")
STATEMENT_OF = {
    **{metric: "INCOME" for metric in INCOME},
    **{metric: "BALANCE_SHEET" for metric in BALANCE_SHEET},
    **{metric: "CASH_FLOW" for metric in CASH_FLOW},
}
_ORDER = {metric: i for i, metric in enumerate((*INCOME, *BALANCE_SHEET, *CASH_FLOW))}
_NAMESPACE = uuid.UUID("3a2c5d18-7b44-4c0e-8b62-9d5b1f3e6a77")


async def assemble_statements(session: AsyncSession, filing_id: uuid.UUID) -> int:
    """(Re)build one filing's statements from its facts under the current mapping version.
    Returns the number of statements. Running it again gives the same rows."""

    filing = await session.get(RegulatoryFiling, filing_id)
    if filing is None:
        raise LookupError(f"no filing {filing_id}")
    rows = await filing_facts(session, filing_id, filing.issuer_id)
    groups: dict[tuple[str, date | None, date], list[NormalizedFinancialFactRow]] = defaultdict(
        list
    )
    for fact, _ in rows:
        statement = STATEMENT_OF.get(fact.canonical_metric)
        end = fact.period_end or fact.instant_date
        if statement is None or end is None:
            continue  # e.g. a cover-page share count belongs to no statement
        groups[(statement, fact.period_start, end)].append(fact)

    source_ids = [uuid.UUID(fact.source_fact_ids[0]) for facts in groups.values() for fact in facts]
    raw = {
        row.source_fact_id: row
        for row in (
            await session.execute(
                select(RawFinancialFactRow).where(
                    RawFinancialFactRow.source_fact_id.in_(source_ids)
                )
            )
        ).scalars()
    }
    await session.execute(
        delete(FinancialStatementRow).where(FinancialStatementRow.filing_id == filing_id)
    )
    for (statement_type, start, end), facts in sorted(
        groups.items(), key=lambda item: (item[0][0], item[0][2], item[0][1] or date.min)
    ):
        facts.sort(key=lambda f: (_ORDER[f.canonical_metric], str(f.normalized_fact_id)))
        statement_id = uuid.uuid5(_NAMESPACE, f"{filing_id}|{statement_type}|{start}|{end}")
        currencies = {f.unit for f in facts if len(f.unit) == 3 and f.unit.isupper()}
        session.add(
            FinancialStatementRow(
                statement_id=statement_id,
                filing_id=filing_id,
                statement_type=statement_type,
                period_start=start,
                period_end=end,
                currency=currencies.pop() if len(currencies) == 1 else None,
                consolidation_scope=filing.consolidation_scope,
                source_language=None,
                mapping_version=facts[0].mapping_version,
            )
        )
        await session.flush()
        for ordinal, fact in enumerate(facts):
            source = raw[uuid.UUID(fact.source_fact_ids[0])]
            session.add(
                StatementLineRow(
                    statement_id=statement_id,
                    ordinal=ordinal,
                    canonical_metric=fact.canonical_metric,
                    source_concept=f"{source.taxonomy}:{source.concept}",
                    source_label=source.label,
                    value=fact.value,
                    unit=fact.unit,
                    fact_id=source.source_fact_id,
                )
            )
    await session.flush()
    return len(groups)
