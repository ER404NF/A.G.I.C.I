"""The canonical metric dictionary and its versioned mapping rules (M8.23-M8.27, M8.57, M8.60).

The dictionary is project-owned and independent of any taxonomy. A metric is mapped from SEVERAL
concepts by priority (never one hard-coded tag), and only STANDARD concepts map automatically: a
company's custom tag is kept raw and routed to review (M8.26). A dimensioned (segment) fact is never
taken for a consolidated one (M8.27). Every outcome is a status from M8.57, so nothing is forced
into a metric to raise coverage.

Sign policy (M8.60-M8.61, project convention, decided in ADR-0020): canonical
values are ECONOMIC and signed. Revenue and profit are positive when they are gains; a capital
expenditure is a cash OUTFLOW and therefore NEGATIVE. A filing that reports capex as a positive
magnitude of payments is mapped with ``sign_multiplier=-1``. The filed value is never altered; the
canonical value is a separate row.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from trading_platform.fundamentals.domain.facts import PeriodType, RawFinancialFact
from trading_platform.fundamentals.normalization.units import UnitFamily, classify_unit

MAPPING_VERSION = "us-gaap-map-v1"
TAXONOMY_VERSION = "us-gaap-2026"  # the release the rules were written against


class NormalizationStatus(StrEnum):
    NORMALIZED = "NORMALIZED"
    UNMAPPED = "UNMAPPED"
    AMBIGUOUS = "AMBIGUOUS"
    UNIT_MISMATCH = "UNIT_MISMATCH"
    PERIOD_MISMATCH = "PERIOD_MISMATCH"
    DIMENSIONED_EXCLUDED = "DIMENSIONED_EXCLUDED"
    CUSTOM_TAG_REVIEW = "CUSTOM_TAG_REVIEW"
    DERIVED = "DERIVED"
    SUPERSEDED = "SUPERSEDED"
    INVALID = "INVALID"


class ReviewStatus(StrEnum):
    APPROVED = "APPROVED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


@dataclass(frozen=True)
class CanonicalMetric:
    name: str
    unit_family: UnitFamily
    period_type: PeriodType
    description: str


def _m(name: str, unit: UnitFamily, period: PeriodType, description: str) -> CanonicalMetric:
    return CanonicalMetric(name, unit, period, description)


_C, _P, _S = UnitFamily.CURRENCY, UnitFamily.PER_SHARE, UnitFamily.SHARES
_D, _I = PeriodType.DURATION, PeriodType.INSTANT

METRICS: dict[str, CanonicalMetric] = {
    m.name: m
    for m in (
        _m("revenue", _C, _D, "Total revenue"),
        _m("cost_of_revenue", _C, _D, "Cost of revenue / cost of goods and services sold"),
        _m("gross_profit", _C, _D, "Revenue less cost of revenue"),
        _m("operating_income", _C, _D, "Operating income (loss)"),
        _m("net_income", _C, _D, "Net income (loss) attributable to the parent"),
        _m("basic_eps", _P, _D, "Basic earnings per share"),
        _m("diluted_eps", _P, _D, "Diluted earnings per share"),
        _m("cash_and_equivalents", _C, _I, "Cash and cash equivalents"),
        _m("accounts_receivable", _C, _I, "Accounts receivable, net, current"),
        _m("inventory", _C, _I, "Inventory, net"),
        _m("current_assets", _C, _I, "Total current assets"),
        _m("total_assets", _C, _I, "Total assets"),
        _m("current_liabilities", _C, _I, "Total current liabilities"),
        _m("total_liabilities", _C, _I, "Total liabilities"),
        _m("stockholders_equity", _C, _I, "Stockholders' equity"),
        _m("operating_cash_flow", _C, _D, "Net cash from operating activities"),
        _m("capital_expenditures", _C, _D, "Capital expenditure, a cash outflow (negative)"),
        _m("free_cash_flow_derived", _C, _D, "Operating cash flow plus capital expenditures"),
        _m("shares_outstanding", _S, _I, "Common shares outstanding"),
        _m("weighted_average_diluted_shares", _S, _D, "Weighted average diluted shares"),
    )
}

# Metrics with no direct source concept: they exist only as derivations (M8.37).
DERIVED_ONLY = frozenset({"free_cash_flow_derived"})


@dataclass(frozen=True)
class MappingRule:
    taxonomy: str
    source_concept: str
    canonical_metric: str
    expected_unit_family: UnitFamily
    period_type: PeriodType
    priority: int  # lower wins
    sign_multiplier: int = 1
    mapping_version: str = MAPPING_VERSION
    taxonomy_version: str = TAXONOMY_VERSION
    valid_from: date | None = None
    valid_to: date | None = None
    review_status: ReviewStatus = ReviewStatus.APPROVED


def _rules() -> list[MappingRule]:
    table: list[tuple[str, str, str, int, int]] = [
        # taxonomy, concept, metric, priority, sign
        ("us-gaap", "Revenues", "revenue", 1, 1),
        ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax", "revenue", 2, 1),
        ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax", "revenue", 3, 1),
        ("us-gaap", "SalesRevenueNet", "revenue", 4, 1),
        ("us-gaap", "CostOfRevenue", "cost_of_revenue", 1, 1),
        ("us-gaap", "CostOfGoodsAndServicesSold", "cost_of_revenue", 2, 1),
        ("us-gaap", "GrossProfit", "gross_profit", 1, 1),
        ("us-gaap", "OperatingIncomeLoss", "operating_income", 1, 1),
        ("us-gaap", "NetIncomeLoss", "net_income", 1, 1),
        ("us-gaap", "ProfitLoss", "net_income", 2, 1),  # includes non-controlling interest
        ("us-gaap", "EarningsPerShareBasic", "basic_eps", 1, 1),
        ("us-gaap", "EarningsPerShareDiluted", "diluted_eps", 1, 1),
        ("us-gaap", "CashAndCashEquivalentsAtCarryingValue", "cash_and_equivalents", 1, 1),
        (
            "us-gaap",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
            "cash_and_equivalents",
            2,
            1,
        ),
        ("us-gaap", "AccountsReceivableNetCurrent", "accounts_receivable", 1, 1),
        ("us-gaap", "InventoryNet", "inventory", 1, 1),
        ("us-gaap", "AssetsCurrent", "current_assets", 1, 1),
        ("us-gaap", "Assets", "total_assets", 1, 1),
        ("us-gaap", "LiabilitiesCurrent", "current_liabilities", 1, 1),
        ("us-gaap", "Liabilities", "total_liabilities", 1, 1),
        ("us-gaap", "StockholdersEquity", "stockholders_equity", 1, 1),
        (
            "us-gaap",
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
            "stockholders_equity",
            2,
            1,
        ),
        (
            "us-gaap",
            "NetCashProvidedByUsedInOperatingActivities",
            "operating_cash_flow",
            1,
            1,
        ),
        # filed as a positive magnitude of payments; canonical capex is the negative outflow
        ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment", "capital_expenditures", 1, -1),
        ("us-gaap", "PaymentsToAcquireProductiveAssets", "capital_expenditures", 2, -1),
        ("dei", "EntityCommonStockSharesOutstanding", "shares_outstanding", 1, 1),
        ("us-gaap", "CommonStockSharesOutstanding", "shares_outstanding", 2, 1),
        (
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "weighted_average_diluted_shares",
            1,
            1,
        ),
    ]
    rules = []
    for taxonomy, concept, metric, priority, sign in table:
        definition = METRICS[metric]
        rules.append(
            MappingRule(
                taxonomy=taxonomy,
                source_concept=concept,
                canonical_metric=metric,
                expected_unit_family=definition.unit_family,
                period_type=definition.period_type,
                priority=priority,
                sign_multiplier=sign,
            )
        )
    return rules


RULES: tuple[MappingRule, ...] = tuple(_rules())
_BY_CONCEPT: dict[tuple[str, str], MappingRule] = {(r.taxonomy, r.source_concept): r for r in RULES}


def rule_for(taxonomy: str, concept: str, *, on: date | None = None) -> MappingRule | None:
    """The rule for one concept, honouring its validity window (a concept can be deprecated)."""

    rule = _BY_CONCEPT.get((taxonomy, concept))
    if rule is None:
        return None
    if on is not None and (
        (rule.valid_from is not None and on < rule.valid_from)
        or (rule.valid_to is not None and on > rule.valid_to)
    ):
        return None
    return rule


@dataclass(frozen=True)
class Assessment:
    status: NormalizationStatus
    rule: MappingRule | None
    flags: tuple[str, ...] = ()


def assess(fact: RawFinancialFact) -> Assessment:
    """Decide, from the fact alone, whether it may become a canonical metric and which rule applies.
    The order matters: a custom tag or a dimensioned fact is stopped before any mapping is tried."""

    if fact.is_custom_concept:
        return Assessment(NormalizationStatus.CUSTOM_TAG_REVIEW, None, ("CUSTOM_TAG",))
    rule = rule_for(fact.taxonomy, fact.concept, on=fact.end_date or fact.instant_date)
    if rule is None:
        return Assessment(NormalizationStatus.UNMAPPED, None)
    if fact.dimensions:
        return Assessment(NormalizationStatus.DIMENSIONED_EXCLUDED, rule, ("DIMENSIONED_FACT",))
    if fact.value_decimal is None:
        return Assessment(NormalizationStatus.INVALID, rule)
    if classify_unit(fact.unit).family is not rule.expected_unit_family:
        return Assessment(NormalizationStatus.UNIT_MISMATCH, rule, ("UNEXPECTED_UNIT",))
    if fact.period_type is not rule.period_type:
        return Assessment(NormalizationStatus.PERIOD_MISMATCH, rule)
    return Assessment(NormalizationStatus.NORMALIZED, rule)
