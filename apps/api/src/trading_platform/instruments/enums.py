"""Closed vocabularies for the instrument master (M3.3, M3.5, M3.6).

Each is a ``StrEnum`` whose *values* are what is stored, and the database
tables carry ``CHECK`` constraints generated from them (``models.py``), so a
typo cannot become a new "type". Adding a member means adding a migration.
"""

from __future__ import annotations

from enum import StrEnum


class InstrumentType(StrEnum):
    """M3.3 asset-class taxonomy — explicit, never a generic ``stock``."""

    EQUITY_COMMON = "EQUITY_COMMON"
    EQUITY_PREFERRED = "EQUITY_PREFERRED"
    ETF = "ETF"
    ETN = "ETN"
    ADR = "ADR"
    GDR = "GDR"
    WARRANT = "WARRANT"
    RIGHT = "RIGHT"
    UNIT = "UNIT"
    CLOSED_END_FUND = "CLOSED_END_FUND"
    MUTUAL_FUND = "MUTUAL_FUND"
    MONEY_MARKET_FUND = "MONEY_MARKET_FUND"
    UIT = "UIT"
    STRUCTURED_PRODUCT = "STRUCTURED_PRODUCT"
    FX_REFERENCE_PAIR = "FX_REFERENCE_PAIR"
    FX_SPOT_PAIR = "FX_SPOT_PAIR"
    CRYPTO_SPOT_PAIR = "CRYPTO_SPOT_PAIR"
    TREASURY_BILL = "TREASURY_BILL"
    TREASURY_NOTE = "TREASURY_NOTE"
    TREASURY_BOND = "TREASURY_BOND"
    TREASURY_TIPS = "TREASURY_TIPS"
    TREASURY_FRN = "TREASURY_FRN"
    CORPORATE_BOND = "CORPORATE_BOND"
    GOVERNMENT_BOND_OTHER = "GOVERNMENT_BOND_OTHER"
    # Reserved now; contract-master logic belongs to the derivatives milestone.
    FUTURE = "FUTURE"
    OPTION = "OPTION"
    INDEX = "INDEX"
    FUND_OTHER = "FUND_OTHER"
    UNKNOWN = "UNKNOWN"


class LifecycleStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    DELISTED = "DELISTED"
    MATURED = "MATURED"
    SUSPENDED = "SUSPENDED"
    UNKNOWN = "UNKNOWN"


class AliasType(StrEnum):
    LISTING_SYMBOL = "LISTING_SYMBOL"
    CQS_SYMBOL = "CQS_SYMBOL"
    NASDAQ_SYMBOL = "NASDAQ_SYMBOL"
    PROVIDER_SYMBOL = "PROVIDER_SYMBOL"
    FORMER_SYMBOL = "FORMER_SYMBOL"
    SEARCH_ALIAS = "SEARCH_ALIAS"
    DISPLAY_ALIAS = "DISPLAY_ALIAS"


class StatusEventType(StrEnum):
    FIRST_SEEN = "FIRST_SEEN"
    ACTIVATED = "ACTIVATED"
    DEACTIVATED = "DEACTIVATED"
    DELISTED = "DELISTED"
    SYMBOL_CHANGED = "SYMBOL_CHANGED"
    NAME_CHANGED = "NAME_CHANGED"
    VENUE_CHANGED = "VENUE_CHANGED"
    PROVIDER_ENABLED = "PROVIDER_ENABLED"
    PROVIDER_DISABLED = "PROVIDER_DISABLED"
    MATURED = "MATURED"
    UNKNOWN_CHANGE = "UNKNOWN_CHANGE"


class CandidateType(StrEnum):
    POSSIBLE_SYMBOL_CHANGE = "POSSIBLE_SYMBOL_CHANGE"
    POSSIBLE_NAME_CHANGE = "POSSIBLE_NAME_CHANGE"
    POSSIBLE_DUPLICATE = "POSSIBLE_DUPLICATE"
    POSSIBLE_MERGER = "POSSIBLE_MERGER"


class CandidateStatus(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"


class IdentifierType(StrEnum):
    """Only identifiers actually received from a source are ever stored —
    an ISIN/CUSIP is never synthesized (M3.5.5)."""

    CUSIP = "CUSIP"
    ISIN = "ISIN"
    FIGI = "FIGI"
    SEDOL = "SEDOL"
    COINBASE_PRODUCT_ID = "COINBASE_PRODUCT_ID"
    ALPACA_ASSET_ID = "ALPACA_ASSET_ID"


class IssuerIdentifierType(StrEnum):
    SEC_CIK = "SEC_CIK"
    KAP_MEMBER_ID = "KAP_MEMBER_ID"
    LEI = "LEI"


class IngestStatus(StrEnum):
    """Lifecycle of one raw source snapshot (M3.5.8, M3.7)."""

    FETCHED = "FETCHED"
    VALIDATED = "VALIDATED"
    STAGED = "STAGED"
    RECONCILED = "RECONCILED"
    REJECTED = "REJECTED"  # failed validation or an anomaly gate
    FAILED = "FAILED"


class RelationshipType(StrEnum):
    ISSUER = "ISSUER"


def values(enum_class: type[StrEnum]) -> tuple[str, ...]:
    """The stored values, for building ``CHECK ... IN (...)`` constraints."""

    return tuple(member.value for member in enum_class)


class SourceHealthState(StrEnum):
    """M3.15. STALE and DISABLED are derived at read time; the others are persisted."""

    HEALTHY = "HEALTHY"
    STALE = "STALE"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"  # the last fetch was refused by validation / an anomaly gate
    DISABLED = "DISABLED"
    NEVER_SYNCED = "NEVER_SYNCED"
