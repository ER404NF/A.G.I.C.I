"""Deterministic classification of publisher items into the event taxonomy (M9.20, M9.6).

Priority is M9.20's: a source-native structured type first, then deterministic rules; a validated
classifier and an LLM come later and are not built. Here:

* the FEED says what its items are only where the registry says so (``default_event_type``): a feed
  of speeches, a feed of CPI releases. A feed that mixes kinds of item says nothing.
* a RULE reads the headline of an item from one named source. Every rule is a pattern that was read
  off real headlines of that source and is kept narrow on purpose: an item no rule matches is left
  untyped, never filed under a guess. ``OTHER`` is not a fallback here.

Each result carries the rule that produced it, so a wrong one can be found and fixed, and the
confidence is a category: a type the source's own structure gave is ``STRUCTURED_PRIMARY`` (from a
primary source), one a headline rule gave is ``INFERRED``. When the feed and a headline rule
disagree the feed wins (it is higher on the ladder) and the disagreement is written into the rule
text rather than lost.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from trading_platform.news.taxonomy import Confidence, EventType

CLASSIFIER_VERSION = "headline-rules-1"

_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
)
_QUARTER = r"(?:first|second|third|fourth) quarter of"


@dataclass(frozen=True)
class Rule:
    rule_id: str
    source_id: str
    pattern: re.Pattern[str]
    event_type: EventType


def _rule(rule_id: str, source_id: str, pattern: str, event_type: EventType) -> Rule:
    return Rule(rule_id, source_id, re.compile(pattern, re.IGNORECASE), event_type)


# Read off the real feeds (2026-10): the Federal Reserve's press releases and the ECB's press and
# statistical press releases. Apostrophes arrive straight or curly.
RULES: tuple[Rule, ...] = (
    _rule(
        "fed.fomc_statement",
        "fed_press",
        r"^Federal Reserve issues FOMC statement$",
        EventType.CENTRAL_BANK_RATE_DECISION,
    ),
    _rule(
        "fed.fomc_minutes",
        "fed_press",
        r"^Minutes of the Federal Open Market Committee\b",
        EventType.CENTRAL_BANK_MINUTES,
    ),
    _rule(
        "fed.discount_rate_minutes",
        "fed_press",
        r"^Minutes of the Board['’]s discount rate meetings?\b",
        EventType.CENTRAL_BANK_MINUTES,
    ),
    _rule(
        "fed.enforcement_action",
        "fed_press",
        r"\benforcement actions?\b",
        EventType.LEGAL_REGULATORY,
    ),
    # the ECB's "account" of a monetary policy meeting is titled just "Meeting of <dates>"
    _rule(
        "ecb.meeting_account",
        "ecb_press",
        r"^Meeting of \d",
        EventType.CENTRAL_BANK_MINUTES,
    ),
    # statistical press releases end in the period they describe
    _rule(
        "ecb.statistical_release",
        "ecb_press",
        rf":\s+(?:{_QUARTER} |{_MONTH} )?\d{{4}}$",
        EventType.OTHER_MACRO_RELEASE,
    ),
)


@dataclass(frozen=True)
class Classification:
    event_type: EventType
    rule: str
    confidence: Confidence


def _by_rules(source_id: str, title: str) -> list[Rule]:
    return [r for r in RULES if r.source_id == source_id and r.pattern.search(title.strip())]


def classify(
    source_id: str,
    title: str,
    *,
    feed_default: str | None = None,
    authority_class: str | None = None,
) -> Classification | None:
    """The type of one item, or None when nothing the source or the rules say supports one."""

    matched = _by_rules(source_id, title)
    if feed_default is not None:
        kind = EventType(feed_default)
        # a feed from a primary source is structure; from anyone else it is only what they report
        confidence = (
            Confidence.STRUCTURED_PRIMARY
            if (authority_class or "").startswith("PRIMARY_")
            else Confidence.REPORTED
        )
        rule = f"feed_default:{kind.value}"
        disagree = [r for r in matched if r.event_type is not kind]
        if disagree:
            rule += "; headline rule " + ", ".join(
                f"{r.rule_id} says {r.event_type.value}" for r in disagree
            )
        return Classification(kind, rule, confidence)
    if not matched:
        return None
    types = {r.event_type for r in matched}
    if len(types) > 1:
        # two rules for one headline that disagree is a rule bug: say nothing rather than pick
        return None
    first = matched[0]
    return Classification(first.event_type, first.rule_id, Confidence.INFERRED)
