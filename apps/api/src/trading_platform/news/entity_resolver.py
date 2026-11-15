"""Which company or instrument is a piece of text about? (M9.19)

A pure function of the text, the registry and a day: nothing here reads a database or a clock,
so the same input gives the same answer on every machine and every run.

M9.19 orders the evidence and forbids the shortcut. The rungs implemented here are the second and
third of the ladder (the first, an identifier the source itself carries, is the filing bridge's,
and the NER and review rungs are not built):

1. a NAME in the alias registry, with the dates it applied: ``ALIAS_REGISTRY``
2. a SYMBOL WITH ITS MARKET NAMED, "(NASDAQ: AAPL)": ``CONTEXT_QUALIFIED_SYMBOL``

and the rule that decides every doubtful case: **a doubt is a refusal, never a guess.** In
particular

* a bare ticker-looking token ("CAT", "$CAT") is never a company; it is reported as a rejection
  and nothing is linked;
* a name registered to more than one entity (on that day) links none of them;
* a name marked ambiguous (an ordinary word: "Target") links only when something else in the same
  text names the same entity;
* a one-word name must be written as it was registered ("Apple", not "apple"), because the
  lower-case word is nearly always the ordinary one;
* a name or a symbol outside the days it applied does not match.

The text is matched on whole words: "Appleton" is not "Apple".
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from trading_platform.news.taxonomy import LinkMethod

RESOLVER_VERSION = "alias-1"

# a company's ticker as it is written in a headline: capitals and digits, a dot or a hyphen inside
_SYMBOL = r"[A-Z0-9][A-Z0-9.\-]{0,9}"
_BARE_SYMBOL = re.compile(r"(?<![A-Za-z0-9$])\$?(" + _SYMBOL + r")(?![A-Za-z0-9])")
# a short run of capitals is what a ticker looks like; the registry refuses it as a plain alias
_TICKER_SHAPED = re.compile(r"^[A-Z][A-Z0-9.\-]{0,4}$")
MIN_ALIAS_LENGTH = 2


class Reason(StrEnum):
    BARE_SYMBOL = "BARE_SYMBOL"  # a ticker-shaped token with no market named
    NAME_OF_SEVERAL = "NAME_OF_SEVERAL"  # the name belongs to more than one entity that day
    SYMBOL_OF_SEVERAL = "SYMBOL_OF_SEVERAL"  # the symbol on that market belongs to several
    AMBIGUOUS_NAME_ALONE = "AMBIGUOUS_NAME_ALONE"  # an ambiguous name nothing else backs up


@dataclass(frozen=True)
class AliasEntry:
    alias_id: uuid.UUID
    entity_type: str  # "ISSUER" | "INSTRUMENT"
    entity_id: uuid.UUID
    alias: str
    normalized: str
    ambiguous: bool
    valid_from: date
    valid_to: date | None


@dataclass(frozen=True)
class SymbolEntry:
    """A listing symbol on a market, for the days it applied. ``issuers`` are the issuers the
    instrument belonged to (with the days that applied), so a symbol can back up its company's
    name."""

    instrument_id: uuid.UUID
    symbol: str
    venue_labels: frozenset[str]  # normalized: the market's acronym, MIC and name
    valid_from: date | None
    valid_to: date | None
    issuers: tuple[tuple[uuid.UUID, date | None, date | None], ...] = ()


@dataclass(frozen=True)
class Candidate:
    entity_type: str
    entity_id: uuid.UUID
    method: str
    matched_value: str


@dataclass(frozen=True)
class Rejection:
    reason: Reason
    value: str


@dataclass(frozen=True)
class Resolution:
    candidates: tuple[Candidate, ...]
    rejections: tuple[Rejection, ...]


def normalize(text: str) -> str:
    """Lower-case, letters and digits only, one space between words. "AT&T's" is "at t s"; the same
    function is applied to a name when it is registered, so the two always agree."""

    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(c if c.isalnum() else " " for c in folded).split())


def looks_like_a_ticker(name: str) -> bool:
    """A short single token in capitals. As a plain name it is the "CAT" mistake M9.19 forbids."""

    stripped = name.strip()
    return _TICKER_SHAPED.fullmatch(stripped) is not None


def _applies(on: date, start: date | None, end: date | None) -> bool:
    return (start is None or start <= on) and (end is None or on <= end)


def _word_pattern(alias: str, *, exact_case: bool) -> re.Pattern[str]:
    # whole words: no letter or digit on either side
    body = r"\s+".join(re.escape(part) for part in alias.split())
    return re.compile(r"(?<![^\W_])" + body + r"(?![^\W_])", 0 if exact_case else re.IGNORECASE)


def _alias_matches(text: str, entry: AliasEntry) -> bool:
    # a one-word name must be written as registered; a longer name is specific enough not to ask
    single = " " not in entry.normalized
    return _word_pattern(entry.alias, exact_case=single).search(text) is not None


def _label_pattern(labels: Iterable[str]) -> re.Pattern[str] | None:
    parts = sorted({label for label in labels if label}, key=len, reverse=True)
    if not parts:
        return None
    alternatives = "|".join(r"\s+".join(re.escape(word) for word in p.split()) for p in parts)
    return re.compile(
        r"(?<![^\W_])(?P<label>(?i:" + alternatives + r"))\s*:\s*(?P<symbol>" + _SYMBOL + r")"
        r"(?![A-Za-z0-9])"
    )


def resolve(
    text: str,
    aliases: Iterable[AliasEntry],
    symbols: Iterable[SymbolEntry],
    on: date,
) -> Resolution:
    """The entities ``text`` is about, as of the day ``on`` (the day the text was published)."""

    candidates: dict[tuple[str, uuid.UUID], Candidate] = {}
    rejections: list[Rejection] = []

    # 1. symbols with their market named: the third rung, found first because it can back a name
    symbol_list = list(symbols)
    qualified_spans: list[tuple[int, int]] = []
    evidence: set[tuple[str, uuid.UUID]] = set()
    labels = {label for listed in symbol_list for label in listed.venue_labels}
    pattern = _label_pattern(labels)
    qualified: dict[tuple[str, uuid.UUID], Candidate] = {}
    for match in pattern.finditer(text) if pattern else ():
        qualified_spans.append(match.span())
        label = normalize(match.group("label"))
        symbol = match.group("symbol").rstrip(".-")
        found = [
            listed
            for listed in symbol_list
            if listed.symbol == symbol
            and label in listed.venue_labels
            and _applies(on, listed.valid_from, listed.valid_to)
        ]
        shown = " ".join(match.group(0).split())
        instruments = {listed.instrument_id for listed in found}
        if len(instruments) > 1:
            rejections.append(Rejection(Reason.SYMBOL_OF_SEVERAL, shown))
            continue
        if not found:
            continue
        symbol_entry = found[0]
        symbol_key = ("INSTRUMENT", symbol_entry.instrument_id)
        qualified[symbol_key] = Candidate(
            "INSTRUMENT",
            symbol_entry.instrument_id,
            LinkMethod.CONTEXT_QUALIFIED_SYMBOL.value,
            shown,
        )
        evidence.add(symbol_key)
        for issuer_id, start, end in symbol_entry.issuers:
            if _applies(on, start, end):
                evidence.add(("ISSUER", issuer_id))

    # 2. names in the alias registry
    active = [a for a in aliases if _applies(on, a.valid_from, a.valid_to)]
    by_name: dict[str, list[AliasEntry]] = {}
    for alias_entry in active:
        if _alias_matches(text, alias_entry):
            by_name.setdefault(alias_entry.normalized, []).append(alias_entry)
    named: dict[tuple[str, uuid.UUID], list[AliasEntry]] = {}
    for name in sorted(by_name):
        rows = sorted(by_name[name], key=lambda e: str(e.alias_id))
        owners = {(e.entity_type, e.entity_id) for e in rows}
        if len(owners) > 1:
            rejections.append(Rejection(Reason.NAME_OF_SEVERAL, rows[0].alias))
            continue
        # one entity under one or more rows (kinds, date ranges): if any row says the name is
        # ambiguous, the name needs backing
        row = next((e for e in rows if e.ambiguous), rows[0])
        name_key = (row.entity_type, row.entity_id)
        named.setdefault(name_key, []).append(row)
        if not row.ambiguous:
            evidence.add(name_key)
    for name_key, rows in named.items():
        if name_key not in evidence:  # every name that matched is ambiguous and nothing backs it up
            rejections.append(Rejection(Reason.AMBIGUOUS_NAME_ALONE, rows[0].alias))
            continue
        # the most specific plain name is the evidence worth showing; the shorter ones it contains
        # say nothing more
        plain = [e for e in rows if not e.ambiguous] or rows
        shown_row = max(plain, key=lambda e: (len(e.normalized), str(e.alias_id)))
        candidates[name_key] = Candidate(
            shown_row.entity_type,
            shown_row.entity_id,
            LinkMethod.ALIAS_REGISTRY.value,
            shown_row.alias,
        )

    # the symbol is the weaker rung: it never stands in for a name that already tied the entity
    for qualified_key, candidate in qualified.items():
        candidates.setdefault(qualified_key, candidate)

    # 3. a ticker-shaped token with no market named is never a company
    known = {listed.symbol for listed in symbol_list}
    seen: set[str] = set()
    for match in _BARE_SYMBOL.finditer(text):
        token = match.group(1)
        inside = any(start <= match.start(1) < end for start, end in qualified_spans)
        if inside or token not in known or token in seen:
            continue
        seen.add(token)
        rejections.append(Rejection(Reason.BARE_SYMBOL, match.group(0)))

    order = {m.value: i for i, m in enumerate(LinkMethod)}
    ranked = sorted(
        candidates.values(), key=lambda c: (order[c.method], c.entity_type, str(c.entity_id))
    )
    return Resolution(tuple(ranked), tuple(rejections))
