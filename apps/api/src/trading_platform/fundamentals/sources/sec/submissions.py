"""SEC submissions JSON to filing metadata (M8.4-M8.7).

Strict where the older M0 zipper was lenient: the parallel arrays must be the same length (a short
array would silently shift every later filing's date), an accession may appear once, and a missing
acceptance time stays missing. The payload is parsed from RAW BYTES so the raw artifact is what gets
hashed and stored first (M8.12).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from trading_platform.fundamentals.domain.filings import (
    FilingIdentityError,
    FilingRecord,
    normalize_cik,
    parse_acceptance,
    parse_accession,
    parse_sec_date,
)

MAX_SUBMISSIONS_BYTES = 64 * 1024 * 1024
_SHARD_NAME = re.compile(r"^CIK\d{10}-submissions-\d{3}\.json$")
SUBMISSIONS_HOST = "https://data.sec.gov"
_ARRAYS = (
    "accessionNumber",
    "filingDate",
    "form",
)
_OPTIONAL_ARRAYS = (
    "reportDate",
    "acceptanceDateTime",
    "primaryDocument",
    "items",
    "isXBRL",
    "isInlineXBRL",
)


class SubmissionsParseError(ValueError):
    """The payload is not a usable SEC submissions document."""


@dataclass(frozen=True)
class SubmissionsShard:
    """A reference to older history held in an additional JSON file (M8.4)."""

    name: str
    filing_from: str | None
    filing_to: str | None
    filing_count: int | None

    @property
    def url(self) -> str:
        return f"{SUBMISSIONS_HOST}/submissions/{self.name}"


@dataclass(frozen=True)
class SubmissionsSnapshot:
    cik: str
    name: str
    tickers: tuple[str, ...]
    exchanges: tuple[str, ...]
    former_names: tuple[str, ...]
    sic: str | None
    entity_type: str | None
    filings: tuple[FilingRecord, ...]
    shards: tuple[SubmissionsShard, ...]


def _optional_flag(value: object) -> bool | None:
    if value in (None, ""):
        return None
    if value in (0, 1, True, False):
        return bool(value)
    raise SubmissionsParseError(f"expected a 0/1 flag, got {value!r}")


def _blank_to_none(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_filing_arrays(cik: str, recent: dict[str, Any]) -> list[FilingRecord]:
    """The compact parallel-array form used by ``filings.recent`` and by history shards."""

    for key in _ARRAYS:
        if not isinstance(recent.get(key), list):
            raise SubmissionsParseError(f"filings are missing the {key!r} array")
    count = len(recent["accessionNumber"])
    columns: dict[str, list[Any]] = {}
    for key in (*_ARRAYS, *_OPTIONAL_ARRAYS):
        column = recent.get(key)
        if column is None:
            columns[key] = [None] * count
            continue
        if not isinstance(column, list) or len(column) != count:
            raise SubmissionsParseError(
                f"the {key!r} array has {len(column) if isinstance(column, list) else 'no'} "
                f"entries but there are {count} accession numbers"
            )
        columns[key] = column

    seen: set[str] = set()
    records: list[FilingRecord] = []
    for i in range(count):
        try:
            accession = parse_accession(str(columns["accessionNumber"][i]))
            if accession.dashed in seen:
                raise SubmissionsParseError(f"accession {accession.dashed} appears twice")
            seen.add(accession.dashed)
            form = _blank_to_none(columns["form"][i])
            if form is None:
                raise SubmissionsParseError(f"filing {accession.dashed} has no form type")
            accepted = _blank_to_none(columns["acceptanceDateTime"][i])
            report = _blank_to_none(columns["reportDate"][i])
            records.append(
                FilingRecord(
                    cik=cik,
                    accession=accession,
                    form_type=form,
                    filed_date=parse_sec_date(str(columns["filingDate"][i])),
                    accepted_at=None if accepted is None else parse_acceptance(accepted),
                    report_period_end=None if report is None else parse_sec_date(report),
                    primary_document=_blank_to_none(columns["primaryDocument"][i]),
                    items=_blank_to_none(columns["items"][i]),
                    is_xbrl=_optional_flag(columns["isXBRL"][i]),
                    is_inline_xbrl=_optional_flag(columns["isInlineXBRL"][i]),
                )
            )
        except FilingIdentityError as exc:
            raise SubmissionsParseError(f"filing #{i + 1}: {exc}") from exc
    return records


def parse_submissions(content: bytes) -> SubmissionsSnapshot:
    if len(content) > MAX_SUBMISSIONS_BYTES:
        raise SubmissionsParseError("the submissions payload is too large")
    try:
        payload = json.loads(content)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SubmissionsParseError("the payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise SubmissionsParseError("the payload must be a JSON object")
    try:
        cik = normalize_cik(payload["cik"])
    except (KeyError, FilingIdentityError) as exc:
        raise SubmissionsParseError("the payload has no valid cik") from exc
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise SubmissionsParseError("the payload has no entity name")

    filings = payload.get("filings", {})
    if not isinstance(filings, dict):
        raise SubmissionsParseError("filings must be an object")
    recent = filings.get("recent")
    records = parse_filing_arrays(cik, recent) if recent is not None else []

    shards: list[SubmissionsShard] = []
    for entry in filings.get("files", []) or []:
        shard_name = entry.get("name") if isinstance(entry, dict) else None
        # a shard name becomes part of a URL, so it must match the published pattern exactly
        if not isinstance(shard_name, str) or not _SHARD_NAME.match(shard_name):
            raise SubmissionsParseError(f"unexpected history file name {shard_name!r}")
        shards.append(
            SubmissionsShard(
                name=shard_name,
                filing_from=_blank_to_none(entry.get("filingFrom")),
                filing_to=_blank_to_none(entry.get("filingTo")),
                filing_count=entry.get("filingCount")
                if isinstance(entry.get("filingCount"), int)
                else None,
            )
        )

    former = tuple(
        str(item["name"]) for item in payload.get("formerNames", []) if isinstance(item, dict)
    )
    return SubmissionsSnapshot(
        cik=cik,
        name=name.strip(),
        tickers=tuple(str(t) for t in payload.get("tickers", [])),
        exchanges=tuple(str(e) for e in payload.get("exchanges", []) if e is not None),
        former_names=former,
        sic=_blank_to_none(payload.get("sic")),
        entity_type=_blank_to_none(payload.get("entityType")),
        filings=tuple(records),
        shards=tuple(shards),
    )


def parse_history_shard(content: bytes, *, cik: str) -> list[FilingRecord]:
    """An additional history file: the same parallel arrays at the top level."""

    try:
        payload = json.loads(content)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SubmissionsParseError("the history file is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise SubmissionsParseError("the history file must be a JSON object")
    return parse_filing_arrays(normalize_cik(cik), payload)
