"""The assistant's fundamentals and filings tools (M10.12, M10.19, M10.26): ``get_fundamentals`` and
``get_filing_list``.

* **M8 is the source of truth.** Values come from the same read side as the API
  (``fundamentals/queries.py``): exact decimal text, the period each value covers, whether it was
  REPORTED by the company or DERIVED here (with its formula), the filing and concept it came from
  and when it became knowable. The assistant is given no way to calculate a ratio or a growth rate
  from anything but these.
* **Point in time is built in and mandatory** (M10.26, M8.67): in a replay a fact is read as
  ``AS_FILED_AT`` the turn's ``as_of``, so a restatement filed later cannot supply the value, end
  the earlier value's life or even appear as a confirmation; a filing that was not yet knowable is
  not listed. The model supplies no time.
* **The instrument names the company.** The model passes an ``instrument_id`` (the chart's, so it
  works in a replay where the profile tool does not); the issuer is the one linked to the instrument
  on the decision day. No issuer, or several, is reported, never guessed.
* **Outside text is fenced.** A concept name (a filer may invent one), an accession, a form or a
  document URL is shown plainly only if it has the shape of a code; otherwise, and for URLs and the
  free-text ``items`` of a filing, it sits under ``untrusted``, cleaned and flagged.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant import permissions
from trading_platform.assistant.tools.common import (
    decision_time,
    json_size,
    plain_identifier,
    untrusted,
    utc,
)
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry, ToolSpec
from trading_platform.assistant.tools.shared import instrument_exists
from trading_platform.fundamentals.domain.filings import V1_FORMS, is_amendment_form
from trading_platform.fundamentals.models import RegulatoryFiling
from trading_platform.fundamentals.normalization.mappings import METRICS
from trading_platform.fundamentals.normalization.pointintime import QueryMode, knowledge_start
from trading_platform.fundamentals.queries import (
    AmendmentFilter,
    MetricPoint,
    PeriodFilter,
    TtmWindow,
    list_filings,
    metric_points,
    ttm_supported,
    ttm_windows,
)
from trading_platform.instruments.enums import RelationshipType
from trading_platform.instruments.models import IssuerInstrumentLink

SessionFactory = async_sessionmaker[AsyncSession]

MAX_PERIODS = 8
FUNDAMENTALS_BYTES = 60_000
DEFAULT_FILINGS = 20
MAX_FILINGS = 50
FILINGS_BYTES = 40_000
MAX_TEXT = 300

UUID = {"type": "string", "format": "uuid"}
PERIODS = ("quarterly", "annual", "ttm")


def _coded(fields: Mapping[str, str | None]) -> tuple[dict[str, str | None], dict[str, Any]]:
    """Each value shown plainly if it has the shape of a code; the others cleaned and fenced."""

    plain: dict[str, str | None] = {}
    fenced: dict[str, Any] = {}
    for name, value in fields.items():
        shown = plain_identifier(value)
        plain[name] = shown
        if value is not None and shown is None:
            fenced[name] = untrusted(value, MAX_TEXT)
    return plain, fenced


async def _issuers(session: AsyncSession, instrument_id: uuid.UUID, day: date) -> list[uuid.UUID]:
    """The issuers linked to the instrument on ``day`` (a link has dates of validity)."""

    rows = await session.execute(
        select(IssuerInstrumentLink.issuer_id)
        .where(
            IssuerInstrumentLink.instrument_id == instrument_id,
            IssuerInstrumentLink.relationship_type == RelationshipType.ISSUER.value,
            or_(IssuerInstrumentLink.valid_from.is_(None), IssuerInstrumentLink.valid_from <= day),
            or_(IssuerInstrumentLink.valid_to.is_(None), IssuerInstrumentLink.valid_to >= day),
        )
        .distinct()
    )
    return sorted(rows.scalars().all())


def _no_single_issuer(instrument_id: str, issuers: list[uuid.UUID]) -> dict[str, Any]:
    return {
        "found": False,
        "instrument_id": instrument_id,
        "reason": "NO_ISSUER_LINKED" if not issuers else "SEVERAL_ISSUERS",
        "issuers": len(issuers),
        "note": (
            "No company is linked to this instrument, so there are no filings or fundamentals "
            "for it."
            if not issuers
            else "Several companies are linked to this instrument; none was chosen for you."
        ),
    }


# -- get_fundamentals ---------------------------------------------------------------------------
def _date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _point(point: MetricPoint) -> dict[str, Any]:
    fact, filing = point.fact, point.filing
    if fact.value is None:  # only valued rows are selected; a null here is a query bug
        raise ValueError(f"normalized fact {fact.normalized_fact_id} has no value")
    # The stored status says what is true NOW (a later filing may have replaced this value), which
    # a replay must not learn; the value shown is by construction the one current in the history
    # the read could see.
    status = "DERIVED" if fact.value_origin == "DERIVED" else "NORMALIZED"
    plain, fenced = _coded(
        {
            "regulator": filing.source,
            "accession": filing.source_filing_id,
            "form": filing.form_type,
            "concept": point.concept,
        }
    )
    return {
        "fact_id": str(fact.normalized_fact_id),
        "value": format(fact.value, "f"),
        "unit": fact.unit,
        "origin": fact.value_origin,
        "status": status,
        "period_start": _date(fact.period_start),
        "period_end": _date(fact.period_end),
        "instant_date": _date(fact.instant_date),
        "period_semantics": fact.period_semantics,
        "flags": list(fact.flags),
        "formula": fact.formula,
        "knowledge_start": utc(fact.knowledge_start),
        "confirmed_by": list(point.confirmed_by),
        "source": {"filing_id": str(filing.filing_id), **plain},
        "untrusted": fenced,
    }


def _derived(window: TtmWindow) -> dict[str, Any]:
    result = window.result
    return {
        "metric": result.metric,
        "status": result.status.value,
        "value": None if result.value is None else format(result.value, "f"),
        "unit": result.unit,
        "reason": None if result.reason is None else result.reason.value,
        "quarter_end": _date(window.quarter_end),
        "period_start": _date(result.period_start),
        "period_end": _date(result.period_end),
        "flags": list(result.flags),
        "formula": result.formula,
        "formula_version": result.formula_version,
        "input_fact_ids": list(result.input_fact_ids),
        "knowledge_start": utc(result.knowledge_start) if result.knowledge_start else None,
    }


def _fundamentals(sessions: SessionFactory) -> ToolSpec:
    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        as_of = context.as_of
        mode = QueryMode.AS_FILED_AT if as_of is not None else QueryMode.LATEST_KNOWN
        instrument_id = uuid.UUID(arguments["instrument_id"])
        period = arguments["period"]
        periods = int(arguments.get("periods", 1))
        wanted = set(arguments.get("metrics", METRICS))
        async with sessions() as session:
            issuers = await _issuers(session, instrument_id, when.date())
            if len(issuers) != 1:
                return _no_single_issuer(arguments["instrument_id"], issuers)
            [issuer_id] = issuers
            points = await metric_points(
                session,
                issuer_id,
                mode=mode,
                as_of=as_of,
                period=PeriodFilter.ANNUAL if period == "annual" else PeriodFilter.QUARTERLY,
            )
        if period == "ttm":
            names = sorted(
                {p.fact.canonical_metric for p in points if ttm_supported(p.fact.canonical_metric)}
                & wanted
            )
            series: dict[str, list[Any]] = {name: ttm_windows(name, points, when) for name in names}
            show: Callable[[Any], dict[str, Any]] = _derived
        else:
            by_metric: dict[str, list[MetricPoint]] = defaultdict(list)
            for p in points:
                if p.fact.canonical_metric in wanted:
                    by_metric[p.fact.canonical_metric].append(p)
            series = dict(by_metric)  # metric_points already orders by metric
            show = _point

        def result_for(count: int) -> dict[str, Any]:
            return {
                "found": True,
                "instrument_id": arguments["instrument_id"],
                "issuer_id": str(issuer_id),
                "knowledge_mode": "point_in_time" if as_of is not None else "latest",
                "as_of": utc(as_of) if as_of is not None else None,
                "period": period,
                "currency": "reported",
                "metrics": {
                    name: [show(p) for p in items[max(len(items) - count, 0) :]]
                    for name, items in series.items()
                },
                "periods_omitted": sum(max(0, len(items) - count) for items in series.values()),
                "note": (
                    "Company-reported values from filings, as decimal text in the reported "
                    "currency; DERIVED values were computed here and carry their formula. "
                    "Balance-sheet values are as-of dates, not periods. "
                    + (
                        "Point-in-time view: only what was knowable at that moment. "
                        if as_of is not None
                        else ""
                    )
                    + "Outside text is under untrusted."
                ),
            }

        count = periods
        body = result_for(count)
        while json_size(body) > FUNDAMENTALS_BYTES and count > 1:
            count -= 1
            body = result_for(count)
        return body

    return ToolSpec(
        name="get_fundamentals",
        version="1.0.0",
        description=(
            "A company's reported financial figures for an instrument (revenue, net income, EPS, "
            "assets, cash flow and so on), per metric, newest periods first kept: quarterly, "
            "annual, or trailing twelve months (derived). Each value says which filing and "
            "concept it came from and when it became known. Never estimate or recompute a "
            "figure that is here."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instrument_id": {**UUID, "description": "The instrument whose company to read."},
                "period": {"type": "string", "enum": list(PERIODS)},
                "periods": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PERIODS,
                    "description": "How many of the newest periods per metric (default 1).",
                },
                "metrics": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": len(METRICS),
                    "uniqueItems": True,
                    "items": {"type": "string", "enum": sorted(METRICS)},
                    "description": "Only these metrics (default: every metric available).",
                },
            },
            "required": ["instrument_id", "period"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=instrument_exists(sessions),
        timeout_ms=8000,
        max_result_bytes=FUNDAMENTALS_BYTES,
        required_permissions=(permissions.FUNDAMENTALS_READ,),
        honors_as_of=True,
    )


# -- get_filing_list ----------------------------------------------------------------------------
def _filing(row: RegulatoryFiling) -> dict[str, Any]:
    plain, fenced = _coded(
        {
            "source": row.source,
            "accession": row.source_filing_id,
            "form_type": row.form_type,
            "fiscal_period": row.fiscal_period,
        }
    )
    return {
        "filing_id": str(row.filing_id),
        **plain,
        "is_amendment": is_amendment_form(row.form_type),
        "in_v1_scope": row.form_type in V1_FORMS,
        "filed_date": _date(row.filed_date),
        "accepted_at": utc(row.accepted_at) if row.accepted_at else None,
        "knowledge_start": utc(knowledge_start(row.accepted_at, row.first_observed_at)),
        "report_period_start": _date(row.report_period_start),
        "report_period_end": _date(row.report_period_end),
        "fiscal_year": row.fiscal_year,
        "amendment_of": str(row.amendment_of) if row.amendment_of else None,
        "untrusted": {
            **fenced,
            "items": untrusted(row.items, MAX_TEXT),
            "url": untrusted(row.primary_document_url, MAX_TEXT),
        },
    }


def _filing_list(sessions: SessionFactory) -> ToolSpec:
    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        instrument_id = uuid.UUID(arguments["instrument_id"])
        limit = int(arguments.get("limit", DEFAULT_FILINGS))
        filed_from = (
            date.fromisoformat(arguments["filed_from"]) if "filed_from" in arguments else None
        )
        filed_to = date.fromisoformat(arguments["filed_to"]) if "filed_to" in arguments else None
        async with sessions() as session:
            issuers = await _issuers(session, instrument_id, when.date())
            if len(issuers) != 1:
                return _no_single_issuer(arguments["instrument_id"], issuers)
            [issuer_id] = issuers
            rows, total = await list_filings(
                session,
                issuer_id,
                form=arguments.get("form"),
                filed_from=filed_from,
                filed_to=filed_to,
                amendments=AmendmentFilter(arguments.get("amendments", "include")),
                as_of=context.as_of,
                limit=limit,
            )

        def result_for(count: int) -> dict[str, Any]:
            return {
                "found": True,
                "instrument_id": arguments["instrument_id"],
                "issuer_id": str(issuer_id),
                "as_of": utc(when),
                "total_matching": total,
                "filings": [_filing(row) for row in rows[:count]],
                "filings_omitted": total - min(count, len(rows)),
                "note": (
                    "The company's regulatory filings, newest first. "
                    + (
                        "Point-in-time view: only filings known by that moment. "
                        if context.as_of is not None
                        else ""
                    )
                    + "Outside text is under untrusted."
                ),
            }

        count = len(rows)
        body = result_for(count)
        while json_size(body) > FILINGS_BYTES and count > 1:
            count -= 1
            body = result_for(count)
        return body

    return ToolSpec(
        name="get_filing_list",
        version="1.0.0",
        description=(
            "The regulatory filings (annual and quarterly reports, current reports and so on) of "
            "an instrument's company, newest first, with form, dates, fiscal period and whether "
            "it amends an earlier filing."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instrument_id": {**UUID, "description": "The instrument whose company to read."},
                "form": {
                    "type": "string",
                    "pattern": "^[0-9A-Za-z/-]{1,32}$",
                    "description": "Only this form, for example 10-K or 8-K.",
                },
                "filed_from": {
                    "type": "string",
                    "format": "date",
                    "description": "Filed on or after.",
                },
                "filed_to": {
                    "type": "string",
                    "format": "date",
                    "description": "Filed on or before.",
                },
                "amendments": {
                    "type": "string",
                    "enum": [m.value for m in AmendmentFilter],
                    "description": "Include (default), exclude or show only amendments.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_FILINGS,
                    "description": f"The most filings to return (default {DEFAULT_FILINGS}).",
                },
            },
            "required": ["instrument_id"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=instrument_exists(sessions),
        timeout_ms=5000,
        max_result_bytes=FILINGS_BYTES,
        required_permissions=(permissions.FILINGS_READ,),
        honors_as_of=True,
    )


def register_fundamentals_tools(registry: ToolRegistry, sessions: SessionFactory) -> None:
    registry.register(_fundamentals(sessions))
    registry.register(_filing_list(sessions))
