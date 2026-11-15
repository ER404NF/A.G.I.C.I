"""Instrument classification (M3.6).

Authority order: (1) explicit source field, (2) authoritative provider mapping,
(3) deterministic security-name rule, (4) manually verified, (5) UNKNOWN.

``classification_confidence`` follows the spec's convention (1.00 explicit /
manual, 0.90 strong deterministic rule, 0.70 weaker heuristic, 0.00 unknown).
These are metadata conventions, NOT calibrated probabilities, and must never
drive trading permission.

A conflict between the explicit ETF flag and a name rule keeps the explicit
field and emits ``CLASSIFICATION_CONFLICT`` (the raw record is retained by the
staging layer). ``ETF=N`` never implies "common stock": the directories mix many
security types, so an unmatched name is UNKNOWN, not guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from trading_platform.instruments.enums import InstrumentType

EXPLICIT = "explicit_source_field"
NAME_RULE = "name_rule"
UNKNOWN_SOURCE = "unclassified"

CLASSIFICATION_CONFLICT = "CLASSIFICATION_CONFLICT"
DEBT_CANDIDATE = "DEBT_OR_ETN_CANDIDATE"


@dataclass(frozen=True)
class Classification:
    instrument_type: InstrumentType
    source: str
    confidence: Decimal
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _rule(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# Ordered: the FIRST match wins, most specific first. "Common Stock and Warrants"
# is a warrant unit, not common stock; "Rights" beats the share words around it.
_NAME_RULES: list[tuple[re.Pattern[str], InstrumentType, Decimal]] = [
    (_rule(r"\bwarrants?\b"), InstrumentType.WARRANT, Decimal("0.90")),
    (_rule(r"\brights?\b(?!\s+(?:and|&)\s+preferred)"), InstrumentType.RIGHT, Decimal("0.90")),
    (_rule(r"\bunits?\b"), InstrumentType.UNIT, Decimal("0.90")),
    (_rule(r"\bpreferred\b"), InstrumentType.EQUITY_PREFERRED, Decimal("0.90")),
    (
        _rule(r"\bamerican depositary (?:shares?|receipts?)\b|\bADSs?\b|\bADRs?\b"),
        InstrumentType.ADR,
        Decimal("0.70"),
    ),
    (
        _rule(r"\b(?:common (?:stock|shares?)|ordinary shares?|common units?)\b"),
        InstrumentType.EQUITY_COMMON,
        Decimal("0.90"),
    ),
]

_DEBT_RE = _rule(
    r"\b(?:senior|subordinated|junior)?\s*notes?\s+due\b|\bdebentures?\b|\bdue\s+20\d\d\b"
)


def classify_us_listing(name: str, *, etf_flag: bool) -> Classification:
    """Classify a Nasdaq Trader directory row."""

    warnings: list[str] = []
    rule_match = next(((t, c) for pattern, t, c in _NAME_RULES if pattern.search(name)), None)

    if etf_flag:
        # Explicit source field wins. A name rule pointing elsewhere is a conflict.
        if rule_match is not None and rule_match[0] not in (InstrumentType.ETF,):
            warnings.append(CLASSIFICATION_CONFLICT)
        return Classification(InstrumentType.ETF, EXPLICIT, Decimal("1.00"), tuple(warnings))

    if _DEBT_RE.search(name):
        # Notes/ETNs need provider or rule verification: never guessed into a type.
        return Classification(
            InstrumentType.UNKNOWN, UNKNOWN_SOURCE, Decimal("0.00"), (DEBT_CANDIDATE,)
        )

    if rule_match is not None:
        instrument_type, confidence = rule_match
        return Classification(instrument_type, NAME_RULE, confidence, tuple(warnings))

    return Classification(InstrumentType.UNKNOWN, UNKNOWN_SOURCE, Decimal("0.00"), ())
