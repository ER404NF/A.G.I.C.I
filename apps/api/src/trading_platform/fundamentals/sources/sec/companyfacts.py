"""SEC company-facts JSON to raw financial facts (M8.14, M8.16-M8.20).

The payload is parsed from RAW BYTES with ``Decimal`` for every number, so ``85000000000`` and
``1.50`` come out exactly as filed; a float would already have lost that (M8.17). NaN and Infinity
literals are refused. Nothing is normalized: no scaling from ``decimals``, no unit conversion, no
period-to-quarter mapping (M8.18-M8.20). Company-facts carries no dimensional contexts and no
``decimals``; those stay empty here rather than being guessed.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Any, NoReturn

from trading_platform.fundamentals.domain.facts import (
    RawFinancialFact,
    fact_identity,
    is_custom_taxonomy,
)
from trading_platform.fundamentals.domain.filings import (
    FilingIdentityError,
    normalize_cik,
    parse_accession,
    parse_sec_date,
)

MAX_COMPANYFACTS_BYTES = 256 * 1024 * 1024


class CompanyFactsParseError(ValueError):
    """The payload is not a usable company-facts document."""


def _refuse_constant(name: str) -> NoReturn:
    raise CompanyFactsParseError(f"{name} is not a valid number in a filing fact")


def _loads(content: bytes) -> Any:
    try:
        return json.loads(content, parse_float=Decimal, parse_constant=_refuse_constant)
    except CompanyFactsParseError:
        raise
    except (ValueError, UnicodeDecodeError) as exc:
        raise CompanyFactsParseError("the payload is not valid JSON") from exc


def _optional_date(value: object, label: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        return parse_sec_date(str(value))
    except FilingIdentityError as exc:
        raise CompanyFactsParseError(f"{label}: {exc}") from exc


def _optional_int(value: object, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise CompanyFactsParseError(f"{label} must be a whole number, got {value!r}")
    return value


def parse_companyfacts(content: bytes) -> tuple[str, list[RawFinancialFact]]:
    """Returns ``(cik, facts)``. Facts keep the order of the payload."""

    if len(content) > MAX_COMPANYFACTS_BYTES:
        raise CompanyFactsParseError("the company-facts payload is too large")
    payload = _loads(content)
    if not isinstance(payload, dict) or not isinstance(payload.get("facts"), dict):
        raise CompanyFactsParseError("the payload has no facts object")
    try:
        cik = normalize_cik(payload["cik"])
    except (KeyError, FilingIdentityError) as exc:
        raise CompanyFactsParseError("the payload has no valid cik") from exc

    facts: list[RawFinancialFact] = []
    repeats: Counter[str] = Counter()
    for taxonomy, concepts in payload["facts"].items():
        if not isinstance(concepts, dict):
            raise CompanyFactsParseError(f"taxonomy {taxonomy!r} must be an object")
        for concept, body in concepts.items():
            if not isinstance(body, dict) or not isinstance(body.get("units"), dict):
                raise CompanyFactsParseError(f"{taxonomy}:{concept} has no units object")
            label = body.get("label") if isinstance(body.get("label"), str) else None
            for unit, entries in body["units"].items():
                if not isinstance(entries, list):
                    raise CompanyFactsParseError(f"{taxonomy}:{concept}[{unit}] must be a list")
                for position, entry in enumerate(entries):
                    where = f"{taxonomy}:{concept}[{unit}][{position}]"
                    facts.append(_fact(cik, taxonomy, concept, label, unit, entry, where, repeats))
    return cik, facts


def _fact(
    cik: str,
    taxonomy: str,
    concept: str,
    label: str | None,
    unit: str,
    entry: object,
    where: str,
    repeats: Counter[str],
) -> RawFinancialFact:
    if not isinstance(entry, dict):
        raise CompanyFactsParseError(f"{where} must be an object")
    value = entry.get("val")
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        raise CompanyFactsParseError(f"{where}: val must be a number, got {value!r}")
    decimal_value = Decimal(value)
    if not decimal_value.is_finite():
        raise CompanyFactsParseError(f"{where}: val is not finite")
    try:
        accession = parse_accession(str(entry.get("accn")))
    except FilingIdentityError as exc:
        raise CompanyFactsParseError(f"{where}: {exc}") from exc
    start = _optional_date(entry.get("start"), f"{where}: start")
    end = _optional_date(entry.get("end"), f"{where}: end")
    if end is None:
        raise CompanyFactsParseError(f"{where}: a fact needs an end/instant date")
    if start is not None and start > end:
        raise CompanyFactsParseError(f"{where}: the period starts after it ends")

    text = format(decimal_value, "f")
    base = fact_identity(
        cik=cik,
        accession=accession.dashed,
        taxonomy=taxonomy,
        concept=concept,
        unit=unit,
        start=None if start is None else start.isoformat(),
        end=end.isoformat(),
        value=text,
    )
    ordinal = repeats[str(base)]
    repeats[str(base)] += 1
    source_id = (
        base
        if ordinal == 0
        else fact_identity(
            cik=cik,
            accession=accession.dashed,
            taxonomy=taxonomy,
            concept=concept,
            unit=unit,
            start=None if start is None else start.isoformat(),
            end=end.isoformat(),
            value=text,
            ordinal=ordinal,
        )
    )
    fiscal_period = entry.get("fp")
    form = entry.get("form")
    frame = entry.get("frame")
    return RawFinancialFact(
        source_fact_id=source_id,
        cik=cik,
        accession=accession.dashed,
        taxonomy=taxonomy,
        concept=concept,
        label=label,
        value_decimal=decimal_value,
        value_text=None,
        unit=unit,
        start_date=start,
        end_date=end if start is not None else None,
        instant_date=end if start is None else None,
        is_custom_concept=is_custom_taxonomy(taxonomy),
        source_locator=f"companyfacts:{taxonomy}:{concept}:{unit}:{accession.dashed}",
        form=form if isinstance(form, str) else None,
        filed_date=_optional_date(entry.get("filed"), f"{where}: filed"),
        fiscal_year=_optional_int(entry.get("fy"), f"{where}: fy"),
        fiscal_period=fiscal_period if isinstance(fiscal_period, str) else None,
        frame=frame if isinstance(frame, str) else None,
    )


def parse_companyconcept(content: bytes) -> tuple[str, list[RawFinancialFact]]:
    """The ``companyconcept`` endpoint: one concept of one company, the same entries as
    company facts. Returns ``(cik, facts)`` with the same ids, so either source is idempotent."""

    if len(content) > MAX_COMPANYFACTS_BYTES:
        raise CompanyFactsParseError("the company-concept payload is too large")
    payload = _loads(content)
    if not isinstance(payload, dict) or not isinstance(payload.get("units"), dict):
        raise CompanyFactsParseError("the payload has no units object")
    taxonomy, concept = payload.get("taxonomy"), payload.get("tag")
    if not isinstance(taxonomy, str) or not isinstance(concept, str) or not taxonomy or not concept:
        raise CompanyFactsParseError("the payload names no taxonomy and tag")
    try:
        cik = normalize_cik(payload["cik"])
    except (KeyError, FilingIdentityError) as exc:
        raise CompanyFactsParseError("the payload has no valid cik") from exc
    label = payload.get("label") if isinstance(payload.get("label"), str) else None
    facts: list[RawFinancialFact] = []
    repeats: Counter[str] = Counter()
    for unit, entries in payload["units"].items():
        if not isinstance(entries, list):
            raise CompanyFactsParseError(f"{taxonomy}:{concept}[{unit}] must be a list")
        for position, entry in enumerate(entries):
            where = f"{taxonomy}:{concept}[{unit}][{position}]"
            facts.append(_fact(cik, taxonomy, concept, label, unit, entry, where, repeats))
    return cik, facts
