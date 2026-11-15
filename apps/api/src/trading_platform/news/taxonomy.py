"""The event taxonomy, version 1 (M9.20), and the vocabularies around an event.

The list is exactly the one in M9.20. M9.6 also mentions ``CENTRAL_BANK_REGULATION`` as an example,
but M9.20 is the later and explicit list, so it governs; a type is added by a new taxonomy version,
never by a classifier writing a string nobody listed.

Classification priority (M9.20) is: a source-native structured type, then deterministic rules, then
a validated classifier, then an LLM. A disagreement from a lower rung with a higher one is recorded,
never substituted silently. Only the first rung exists so far.
"""

from __future__ import annotations

from enum import StrEnum

TAXONOMY_VERSION = "1"


class EventType(StrEnum):
    REGULATORY_FILING = "REGULATORY_FILING"
    EARNINGS = "EARNINGS"
    GUIDANCE = "GUIDANCE"
    DIVIDEND = "DIVIDEND"
    BUYBACK = "BUYBACK"
    SPLIT = "SPLIT"
    CAPITAL_RAISE = "CAPITAL_RAISE"
    M_AND_A = "M_AND_A"
    MANAGEMENT_CHANGE = "MANAGEMENT_CHANGE"
    LEGAL_REGULATORY = "LEGAL_REGULATORY"
    PRODUCT = "PRODUCT"
    CYBER_SECURITY = "CYBER_SECURITY"
    SUPPLY_CHAIN = "SUPPLY_CHAIN"
    CENTRAL_BANK_RATE_DECISION = "CENTRAL_BANK_RATE_DECISION"
    CENTRAL_BANK_MINUTES = "CENTRAL_BANK_MINUTES"
    CENTRAL_BANK_SPEECH = "CENTRAL_BANK_SPEECH"
    INFLATION_RELEASE = "INFLATION_RELEASE"
    LABOR_RELEASE = "LABOR_RELEASE"
    GDP_RELEASE = "GDP_RELEASE"
    OTHER_MACRO_RELEASE = "OTHER_MACRO_RELEASE"
    GEOPOLITICAL = "GEOPOLITICAL"
    SANCTIONS_TRADE_POLICY = "SANCTIONS_TRADE_POLICY"
    ENERGY_COMMODITY = "ENERGY_COMMODITY"
    CREDIT_RATING = "CREDIT_RATING"
    ANALYST_ACTION = "ANALYST_ACTION"
    GENERAL_COMPANY_NEWS = "GENERAL_COMPANY_NEWS"
    OTHER = "OTHER"


EVENT_TYPES: tuple[str, ...] = tuple(t.value for t in EventType)


class Confidence(StrEnum):
    """How an event came to be believed, as a category and never a made-up probability (M9.32 says
    there is no single truth score). Our own words, not the spec's: a structured field the primary
    source itself published; a publisher's report without structure; our own inference."""

    STRUCTURED_PRIMARY = "STRUCTURED_PRIMARY"
    REPORTED = "REPORTED"
    INFERRED = "INFERRED"


CONFIDENCES: tuple[str, ...] = tuple(c.value for c in Confidence)


class LinkMethod(StrEnum):
    """How an event was tied to a company or instrument, in the order M9.19 tries them. A weaker
    method is never allowed to stand in for a stronger one that was available."""

    EXPLICIT_SOURCE_ID = "EXPLICIT_SOURCE_ID"  # the source named the entity (a CIK, a KAP code)
    CANONICAL_REGISTRY = "CANONICAL_REGISTRY"  # our own issuer/instrument master
    ALIAS_REGISTRY = "ALIAS_REGISTRY"  # a name in our alias registry, found in the text
    CONTEXT_QUALIFIED_SYMBOL = "CONTEXT_QUALIFIED_SYMBOL"  # "(NASDAQ: AAPL)", never a bare token
    NER_CANDIDATE = "NER_CANDIDATE"  # a name found in text; a candidate until reviewed
    MANUAL_REVIEW = "MANUAL_REVIEW"  # a person decided


LINK_METHODS: tuple[str, ...] = tuple(m.value for m in LinkMethod)
ENTITY_TYPES: tuple[str, ...] = ("ISSUER", "INSTRUMENT")


class AliasKind(StrEnum):
    """What kind of name an alias is (M9.19 "legal company name", "aliases"). The kind explains
    the name; it does not change how it is matched."""

    LEGAL_NAME = "LEGAL_NAME"
    TRADE_NAME = "TRADE_NAME"
    FORMER_NAME = "FORMER_NAME"
    ABBREVIATION = "ABBREVIATION"


ALIAS_KINDS: tuple[str, ...] = tuple(k.value for k in AliasKind)


class ScheduleStatus(StrEnum):
    """What a calendar entry claims about itself (M9.22). Our own words: the spec names the
    calendar, not its states. A date the publisher has fixed is CONFIRMED; one only expected ("a
    reporting window") is EXPECTED; one that will not happen is CANCELLED."""

    EXPECTED = "EXPECTED"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


SCHEDULE_STATUSES: tuple[str, ...] = tuple(s.value for s in ScheduleStatus)


class SchedulePrecision(StrEnum):
    """An exact moment, or a window ("KAP expected reporting window", a release known only by its
    day). A window is never narrowed to its start."""

    EXACT = "EXACT"
    WINDOW = "WINDOW"


SCHEDULE_PRECISIONS: tuple[str, ...] = tuple(p.value for p in SchedulePrecision)


class DiscoveryClass(StrEnum):
    """What a discovery query is for (M9.8). Priority orders them when there is not time for all:
    M9.8 gives P0 official releases, P1 portfolio, P2 active chart, P3 watchlist, P4 macro, P5
    exploratory AI research. It names GEOPOLITICAL and USER_SAVED without a priority; a person's
    saved query ranks with the watchlist and a geopolitical one with macro (our reading)."""

    PORTFOLIO = "PORTFOLIO"
    ACTIVE_CHART = "ACTIVE_CHART"
    WATCHLIST = "WATCHLIST"
    MACRO = "MACRO"
    GEOPOLITICAL = "GEOPOLITICAL"
    USER_SAVED = "USER_SAVED"
    AI_RESEARCH = "AI_RESEARCH"


DISCOVERY_CLASSES: tuple[str, ...] = tuple(c.value for c in DiscoveryClass)
DISCOVERY_PRIORITY: dict[str, int] = {
    "PORTFOLIO": 1,
    "ACTIVE_CHART": 2,
    "WATCHLIST": 3,
    "USER_SAVED": 3,
    "MACRO": 4,
    "GEOPOLITICAL": 4,
    "AI_RESEARCH": 5,
}
# how far back one request looks: GDELT's own timespan units, a closed list so a query cannot ask
# for a month of the whole world
DISCOVERY_TIMESPANS: tuple[str, ...] = ("15min", "1h", "6h", "24h", "3d")
# the sources that only point at other sources' stories: never typed into events (ADR-0048)
DISCOVERY_SOURCE_IDS: frozenset[str] = frozenset({"gdelt"})
# who made a query: only a person may make one of the classes that rank above research
QUERY_ORIGINS: tuple[str, ...] = ("PERSON", "AI")


class MacroKind(StrEnum):
    """What a macro value is (M9.23). A release states an ACTUAL for its period and, about the
    period before it, what it PREVIOUSLY said and what it now says (REVISED_PREVIOUS). A CONSENSUS
    is a forecast from a separate data source, never from the release and never from a model."""

    ACTUAL = "ACTUAL"
    PREVIOUS = "PREVIOUS"
    REVISED_PREVIOUS = "REVISED_PREVIOUS"
    CONSENSUS = "CONSENSUS"


MACRO_KINDS: tuple[str, ...] = tuple(k.value for k in MacroKind)
# a closed list: a surprise compares two numbers, so they must be in the same unit
MACRO_UNITS: tuple[str, ...] = (
    "PERCENT",
    "PERCENTAGE_POINTS",
    "BASIS_POINTS",
    "INDEX_POINTS",
    "COUNT",
    "THOUSANDS",
    "MILLIONS",
    "BILLIONS",
    "CURRENCY_USD",
    "CURRENCY_EUR",
    "CURRENCY_TRY",
)
SEASONAL_ADJUSTMENTS: tuple[str, ...] = ("SA", "NSA", "NOT_APPLICABLE", "UNKNOWN")
MACRO_SOURCE_KINDS: tuple[str, ...] = ("OFFICIAL_RELEASE", "CONSENSUS_PROVIDER")
