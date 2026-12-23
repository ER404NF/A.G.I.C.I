"""An XBRL instance document to raw financial facts (M8.14, M8.16-M8.21, M8.27).

Unlike company facts, an instance carries contexts (dimensions), ``decimals`` and the taxonomy
version (in the namespace address). Everything is kept as reported: no scaling, no normalization.
The XML is parsed by ``xml_safety``; taxonomy references inside the document are never fetched.

A taxonomy is identified by its namespace ADDRESS, never by the prefix a filer chose: an extension
that calls itself ``us-gaap`` is still custom.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

from trading_platform.fundamentals.domain.facts import (
    STANDARD_TAXONOMIES,
    RawFinancialFact,
    fact_identity,
)
from trading_platform.fundamentals.domain.filings import normalize_cik, parse_accession
from trading_platform.fundamentals.sources.xml_safety import check_xml

XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"
_XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"
_STANDARD = (
    (re.compile(r"^https?://fasb\.org/us-gaap/(\d{4}[\d-]*)$"), "us-gaap"),
    (re.compile(r"^https?://fasb\.org/srt/(\d{4}[\d-]*)$"), "srt"),
    (re.compile(r"^https?://xbrl\.sec\.gov/dei/(\d{4}[\d-]*)$"), "dei"),
    (re.compile(r"^https?://xbrl\.sec\.gov/invest/(\d{4}[\d-]*)$"), "invest"),
    (re.compile(r"^https?://xbrl\.ifrs\.org/taxonomy/(\d{4}[\d-]*)/ifrs-full$"), "ifrs-full"),
)


MAX_EXPONENT = 100  # far beyond any amount or ratio a filing reports


class InstanceParseError(ValueError):
    """The document is not a usable XBRL instance."""


def taxonomy_of(namespace: str, prefix: str) -> tuple[str, str | None]:
    """``(taxonomy, version)`` for a namespace address."""

    for pattern, name in _STANDARD:
        match = pattern.match(namespace)
        if match:
            return name, match.group(1)
    if prefix in STANDARD_TAXONOMIES or not prefix:
        return f"custom:{prefix or 'default'}", None
    return prefix, None


def _date(text: str | None, where: str) -> date:
    try:
        return date.fromisoformat((text or "").strip()[:10])
    except ValueError as exc:
        raise InstanceParseError(f"{where}: not a date") from exc


def _measure(element: ET.Element) -> str:
    return (element.text or "").strip().split(":")[-1]


def _units(root: ET.Element) -> dict[str, str]:
    units: dict[str, str] = {}
    for unit in root.findall(f"{XBRLI}unit"):
        divide = unit.find(f"{XBRLI}divide")
        if divide is None:
            text = "*".join(_measure(m) for m in unit.findall(f"{XBRLI}measure"))
        else:
            over = divide.findall(f"{XBRLI}unitNumerator/{XBRLI}measure")
            under = divide.findall(f"{XBRLI}unitDenominator/{XBRLI}measure")
            text = "*".join(map(_measure, over)) + "/" + "*".join(map(_measure, under))
        units[unit.get("id", "")] = text
    return units


def _contexts(
    root: ET.Element,
) -> dict[str, tuple[date | None, date | None, date | None, dict[str, str]]]:
    contexts: dict[str, tuple[date | None, date | None, date | None, dict[str, str]]] = {}
    for context in root.findall(f"{XBRLI}context"):
        key = context.get("id", "")
        period = context.find(f"{XBRLI}period")
        if period is None:
            raise InstanceParseError(f"context {key} has no period")
        instant = period.find(f"{XBRLI}instant")
        start = end = at = None
        if instant is not None:
            at = _date(instant.text, f"context {key}")
        else:
            start = _date(period.findtext(f"{XBRLI}startDate"), f"context {key}")
            end = _date(period.findtext(f"{XBRLI}endDate"), f"context {key}")
            if start > end:
                raise InstanceParseError(f"context {key}: the period starts after it ends")
        dimensions = {
            (member.get("dimension") or ""): (member.text or "").strip()
            for member in context.iter(f"{XBRLDI}explicitMember")
        }
        contexts[key] = (start, end, at, dimensions)
    return contexts


def parse_instance(
    content: bytes, *, cik: str, accession: str, form: str | None = None, filed: date | None = None
) -> tuple[list[RawFinancialFact], dict[str, str]]:
    """``(facts, taxonomy versions)``. Nil facts are skipped: nothing was reported."""

    check_xml(content)
    cik = normalize_cik(cik)
    accession = parse_accession(accession).dashed
    prefixes: dict[str, str] = {}
    root: ET.Element | None = None
    stream = ET.iterparse(io.BytesIO(content), events=("start-ns", "start"))  # noqa: S314
    for event, item in stream:
        if event == "start-ns":
            prefix, uri = item
            prefixes.setdefault(uri, prefix)
        elif root is None:
            root = item
    if root is None or root.tag != f"{XBRLI}xbrl":
        raise InstanceParseError("the root element is not xbrli:xbrl")
    units, contexts = _units(root), _contexts(root)
    versions: dict[str, str] = {}
    facts: list[RawFinancialFact] = []
    repeats: Counter[str] = Counter()
    for element in root:
        context_id = element.get("contextRef")
        if context_id is None or element.get(_XSI_NIL) == "true":
            continue
        namespace, _, concept = element.tag[1:].partition("}")
        taxonomy, version = taxonomy_of(namespace, prefixes.get(namespace, ""))
        if version is not None:
            versions[taxonomy] = version
        if context_id not in contexts:
            raise InstanceParseError(f"{concept} refers to the unknown context {context_id}")
        start, end, instant, dimensions = contexts[context_id]
        unit_ref = element.get("unitRef")
        text = (element.text or "").strip()
        value: Decimal | None = None
        unit = ""
        if unit_ref is not None:
            if unit_ref not in units:
                raise InstanceParseError(f"{concept} refers to the unknown unit {unit_ref}")
            unit = units[unit_ref]
            try:
                value = Decimal(text)
            except InvalidOperation as exc:
                raise InstanceParseError(f"{concept}: not a number") from exc
            if not value.is_finite():
                raise InstanceParseError(f"{concept}: not a finite number")
            exponent = value.as_tuple().exponent
            if not isinstance(exponent, int) or abs(exponent) > MAX_EXPONENT:
                # written out in full, "1E+999999999" would take a gigabyte
                raise InstanceParseError(f"{concept}: the exponent is out of range")
        elif not text:
            continue
        shown = format(value, "f") if value is not None else text
        identity = {
            "cik": cik,
            "accession": accession,
            "taxonomy": taxonomy,
            "concept": concept,
            "unit": unit,
            "start": None if start is None else start.isoformat(),
            "end": (end or instant).isoformat(),  # type: ignore[union-attr]
            "value": shown + "|" + ";".join(f"{k}={v}" for k, v in sorted(dimensions.items())),
        }
        base = fact_identity(**identity)  # type: ignore[arg-type]
        ordinal = repeats[str(base)]
        repeats[str(base)] += 1
        decimals = element.get("decimals")
        facts.append(
            RawFinancialFact(
                source_fact_id=base if ordinal == 0 else fact_identity(**identity, ordinal=ordinal),  # type: ignore[arg-type]
                cik=cik,
                accession=accession,
                taxonomy=taxonomy,
                concept=concept,
                label=None,
                value_decimal=value,
                value_text=None if value is not None else text,
                unit=unit,
                start_date=start,
                end_date=end,
                instant_date=instant,
                dimensions=dimensions,
                decimals=int(decimals) if decimals and decimals.lstrip("-").isdigit() else None,
                context_id=context_id,
                is_custom_concept=taxonomy not in STANDARD_TAXONOMIES,
                source_locator=f"instance:{context_id}:{concept}",
                form=form,
                filed_date=filed,
                taxonomy_version=version,
            )
        )
    return facts, versions
