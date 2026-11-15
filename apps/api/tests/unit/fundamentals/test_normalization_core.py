"""M8 normalization core: periods, units, mappings, duplicates, point-in-time."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.normalization.duplicates import Candidate, resolve
from trading_platform.fundamentals.normalization.mappings import (
    METRICS,
    RULES,
    NormalizationStatus,
    assess,
    rule_for,
)
from trading_platform.fundamentals.normalization.periods import (
    PeriodSemantics,
    classify_period,
    contiguous,
    duration_days,
)
from trading_platform.fundamentals.normalization.pointintime import (
    FactKey,
    KnownFact,
    QueryMode,
    build_versions,
    knowledge_start,
    select_version,
)
from trading_platform.fundamentals.normalization.units import UnitFamily, classify_unit

D = date
DEFAULT_START, DEFAULT_END = date(2026, 4, 1), date(2026, 6, 30)


def fact(
    concept: str = "Revenues",
    *,
    taxonomy: str = "us-gaap",
    value: str = "100",
    unit: str = "USD",
    start: date | None = DEFAULT_START,
    end: date | None = DEFAULT_END,
    accession: str = "0000320193-26-000123",
    dimensions: dict[str, str] | None = None,
    custom: bool = False,
    fact_id: str | None = None,
    numeric: bool = True,
) -> RawFinancialFact:
    instant = end if start is None else None
    return RawFinancialFact(
        source_fact_id=uuid.UUID(fact_id) if fact_id else uuid.uuid4(),
        cik="0000320193",
        accession=accession,
        taxonomy=taxonomy,
        concept=concept,
        label=None,
        value_decimal=Decimal(value) if numeric else None,
        value_text=None if numeric else "n/a",
        unit=unit,
        start_date=start,
        end_date=None if start is None else end,
        instant_date=instant,
        dimensions=dimensions or {},
        is_custom_concept=custom,
    )


class TestPeriods:
    def test_days_are_inclusive(self) -> None:
        assert duration_days(D(2026, 1, 1), D(2026, 3, 31)) == 90
        with pytest.raises(ValueError):
            duration_days(D(2026, 2, 1), D(2026, 1, 1))

    @pytest.mark.parametrize(
        ("start", "end", "expected"),
        [
            (D(2026, 1, 1), D(2026, 3, 31), PeriodSemantics.QUARTER_ONLY),
            (D(2026, 1, 1), D(2026, 6, 30), PeriodSemantics.YTD_2Q),
            (D(2026, 1, 1), D(2026, 9, 30), PeriodSemantics.YTD_3Q),
            (D(2026, 1, 1), D(2026, 12, 31), PeriodSemantics.ANNUAL),
            # a 52/53-week retail calendar is not a calendar quarter
            (D(2025, 2, 2), D(2025, 5, 3), PeriodSemantics.QUARTER_ONLY),  # 13 weeks
            (D(2025, 2, 2), D(2026, 1, 31), PeriodSemantics.ANNUAL),  # 52 weeks
            (D(2024, 2, 4), D(2025, 2, 1), PeriodSemantics.ANNUAL),
            (D(2025, 2, 2), D(2025, 8, 2), PeriodSemantics.YTD_2Q),  # 26 weeks
        ],
    )
    def test_durations_are_classified_from_their_own_dates(
        self, start: date, end: date, expected: PeriodSemantics
    ) -> None:
        assert classify_period(start, end, None).semantics is expected

    def test_an_odd_duration_is_unclassified_and_flagged_not_rounded(self) -> None:
        odd = classify_period(D(2026, 1, 1), D(2026, 2, 15), None)  # 46 days
        assert odd.semantics is PeriodSemantics.UNCLASSIFIED and odd.unusual_duration
        assert classify_period(D(2026, 1, 1), None, None).unusual_duration

    def test_instant_and_fiscal_label_cross_check(self) -> None:
        assert classify_period(None, None, D(2026, 6, 30)).semantics is PeriodSemantics.INSTANT
        q2_ytd = classify_period(D(2026, 1, 1), D(2026, 6, 30), None, "Q2")
        assert q2_ytd.semantics is PeriodSemantics.YTD_2Q and q2_ytd.fp_consistent is True
        # a Q2 label on a nine-month fact: the DURATION decides, the label only flags the doubt
        mismatch = classify_period(D(2026, 1, 1), D(2026, 9, 30), None, "Q2")
        assert mismatch.semantics is PeriodSemantics.YTD_3Q and mismatch.fp_consistent is False
        assert classify_period(D(2026, 1, 1), D(2026, 3, 31), None).fp_consistent is None

    def test_a_q2_filing_carries_three_and_six_month_facts_with_the_same_label(self) -> None:
        three = classify_period(D(2026, 4, 1), D(2026, 6, 30), None, "Q2")
        six = classify_period(D(2026, 1, 1), D(2026, 6, 30), None, "Q2")
        assert (three.semantics, six.semantics) == (
            PeriodSemantics.QUARTER_ONLY,
            PeriodSemantics.YTD_2Q,
        )

    def test_contiguity(self) -> None:
        assert contiguous(D(2026, 3, 31), D(2026, 4, 1))
        assert not contiguous(D(2026, 3, 31), D(2026, 4, 2))


class TestUnits:
    def test_families(self) -> None:
        assert classify_unit("USD").family is UnitFamily.CURRENCY
        assert classify_unit("TRY").currency == "TRY"
        assert classify_unit("USD/shares").family is UnitFamily.PER_SHARE
        assert classify_unit("shares").family is UnitFamily.SHARES
        assert classify_unit("pure").family is UnitFamily.PURE
        for other in ("usd", "USD/share", "acre", "USDX", ""):
            assert classify_unit(other).family is UnitFamily.OTHER


class TestMappings:
    def test_the_dictionary_is_the_spec_list_and_every_rule_points_into_it(self) -> None:
        expected = {
            "revenue", "cost_of_revenue", "gross_profit", "operating_income", "net_income",
            "basic_eps", "diluted_eps", "cash_and_equivalents", "accounts_receivable",
            "inventory", "current_assets", "total_assets", "current_liabilities",
            "total_liabilities", "stockholders_equity", "operating_cash_flow",
            "capital_expenditures", "free_cash_flow_derived", "shares_outstanding",
            "weighted_average_diluted_shares",
        }  # fmt: skip
        assert set(METRICS) == expected
        assert all(rule.canonical_metric in METRICS for rule in RULES)
        assert {r.canonical_metric for r in RULES} == expected - {"free_cash_flow_derived"}

    def test_a_metric_has_several_concepts_with_distinct_priorities(self) -> None:
        revenue = [r for r in RULES if r.canonical_metric == "revenue"]
        assert len(revenue) >= 3
        assert len({r.priority for r in revenue}) == len(revenue)

    def test_a_standard_concept_normalizes_with_its_rule_and_version(self) -> None:
        result = assess(fact())
        assert result.status is NormalizationStatus.NORMALIZED
        assert result.rule is not None and result.rule.mapping_version == "us-gaap-map-v1"

    def test_custom_tags_are_kept_raw_and_sent_to_review_never_fuzzy_matched(self) -> None:
        result = assess(fact("RevenuesCustom", taxonomy="aapl", custom=True))
        assert result.status is NormalizationStatus.CUSTOM_TAG_REVIEW
        assert result.rule is None and "CUSTOM_TAG" in result.flags
        # even a custom tag whose NAME equals a standard concept is not mapped
        assert assess(fact("Revenues", taxonomy="aapl", custom=True)).rule is None

    def test_unknown_standard_concepts_are_unmapped_not_guessed(self) -> None:
        assert assess(fact("SomethingNew")).status is NormalizationStatus.UNMAPPED

    def test_a_segment_fact_is_never_consolidated_revenue(self) -> None:
        result = assess(fact(dimensions={"ProductOrServiceAxis": "iPhoneMember"}))
        assert result.status is NormalizationStatus.DIMENSIONED_EXCLUDED
        assert "DIMENSIONED_FACT" in result.flags

    def test_unit_and_period_type_are_checked_not_converted(self) -> None:
        assert assess(fact(unit="shares")).status is NormalizationStatus.UNIT_MISMATCH
        assert assess(fact("EarningsPerShareBasic", unit="USD")).status is (
            NormalizationStatus.UNIT_MISMATCH
        )
        assert assess(fact("Revenues", start=None)).status is NormalizationStatus.PERIOD_MISMATCH
        assert assess(fact("Assets", start=D(2026, 1, 1))).status is (
            NormalizationStatus.PERIOD_MISMATCH
        )
        assert assess(fact(numeric=False)).status is NormalizationStatus.INVALID

    def test_any_currency_is_an_acceptable_currency_family(self) -> None:
        assert assess(fact("Assets", unit="TRY", start=None)).status is (
            NormalizationStatus.NORMALIZED
        )

    def test_capex_is_canonically_negative(self) -> None:
        rule = rule_for("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment")
        assert rule is not None and rule.sign_multiplier == -1
        revenue = rule_for("us-gaap", "Revenues")
        assert revenue is not None and revenue.sign_multiplier == 1

    def test_dei_shares_outstanding_is_an_instant_shares_metric(self) -> None:
        result = assess(
            fact("EntityCommonStockSharesOutstanding", taxonomy="dei", unit="shares", start=None)
        )
        assert result.status is NormalizationStatus.NORMALIZED
        assert result.rule is not None and result.rule.canonical_metric == "shares_outstanding"


def cand(concept: str = "Revenues", **kwargs: object) -> Candidate:
    f = fact(concept, **kwargs)  # type: ignore[arg-type]
    rule = rule_for(f.taxonomy, f.concept)
    assert rule is not None
    return Candidate(f, rule)


class TestDuplicates:
    def test_a_fact_from_the_target_filing_beats_a_later_restatement(self) -> None:
        own = cand(value="100", accession="A-1")
        later = cand(value="120", accession="A-2")
        result = resolve([later, own], target_accession="A-1")
        assert result.status is NormalizationStatus.NORMALIZED
        assert result.chosen is own and result.reason == "from the target filing"

    def test_mapping_priority_breaks_a_tie_between_concepts(self) -> None:
        primary = cand("Revenues", value="100")
        alternate = cand("SalesRevenueNet", value="105")
        result = resolve([alternate, primary])
        assert result.chosen is primary and result.reason == "by mapping priority"

    def test_the_same_value_seen_twice_is_one_fact_and_deterministic(self) -> None:
        a = cand(value="100.0", fact_id="00000000-0000-0000-0000-000000000002")
        b = cand(value="100", fact_id="00000000-0000-0000-0000-000000000001")
        for order in ([a, b], [b, a]):
            result = resolve(order)
            assert result.status is NormalizationStatus.NORMALIZED
            assert result.chosen is b and result.duplicates == (a,)

    def test_different_values_at_the_same_rank_are_ambiguous_and_nothing_is_picked(self) -> None:
        low, high = cand(value="100"), cand(value="999")
        result = resolve([high, low])
        assert result.status is NormalizationStatus.AMBIGUOUS
        assert result.chosen is None and len(result.competing) == 2
        assert {c.fact.value_decimal for c in result.competing} == {Decimal(100), Decimal(999)}

    def test_ambiguity_is_only_between_the_top_ranked(self) -> None:
        primary = cand("Revenues", value="100")
        alternate = cand("SalesRevenueNet", value="999")  # lower priority, ignored
        assert resolve([primary, alternate]).chosen is primary

    def test_empty_and_non_numeric_input_fail_loudly(self) -> None:
        with pytest.raises(ValueError):
            resolve([])
        with pytest.raises(ValueError, match="numeric"):
            resolve([cand(numeric=False), cand(numeric=False, value="1")])


T0 = datetime(2026, 5, 1, 12, tzinfo=UTC)
KEY = FactKey("i1", "revenue", D(2026, 1, 1), D(2026, 3, 31), None, "USD")


def known(value: str, accession: str, days: int, fid: str = "x") -> KnownFact:
    return KnownFact(
        KEY, Decimal(value), accession, f"{accession}-{fid}", T0 + timedelta(days=days)
    )


class TestPointInTime:
    def test_knowledge_start_is_the_later_of_regulator_and_our_observation(self) -> None:
        early, late = T0, T0 + timedelta(minutes=5)
        assert knowledge_start(early, late) == late  # we saw it later than the regulator stamped it
        assert knowledge_start(late, early) == late
        assert knowledge_start(None, late) == late  # never invented from a filing date
        with pytest.raises(ValueError, match="timezone"):
            knowledge_start(datetime(2026, 1, 1), late)

    def test_a_restatement_supersedes_from_its_own_knowledge_start_only(self) -> None:
        versions = build_versions([known("120", "A-2", 90), known("100", "A-1", 0)])
        assert [v.value for v in versions] == [Decimal("100"), Decimal("120")]
        assert versions[0].knowledge_end == versions[1].knowledge_start == T0 + timedelta(days=90)
        assert versions[1].knowledge_end is None

    def test_the_same_value_repeated_confirms_instead_of_superseding(self) -> None:
        versions = build_versions(
            [known("100", "A-1", 0), known("100.00", "A-2", 90), known("100", "A-3", 200)]
        )
        assert len(versions) == 1 and versions[0].accession == "A-1"
        assert versions[0].confirmed_by == ("A-2", "A-3") and versions[0].knowledge_end is None

    def test_a_value_that_reverts_is_a_new_version(self) -> None:
        versions = build_versions(
            [known("100", "A-1", 0), known("120", "A-2", 30), known("100", "A-3", 60)]
        )
        assert [v.value for v in versions] == [Decimal(100), Decimal(120), Decimal(100)]

    def test_input_order_never_changes_the_history(self) -> None:
        facts = [known("100", "A-1", 0), known("120", "A-2", 30), known("130", "A-3", 30)]
        assert build_versions(facts) == build_versions(list(reversed(facts)))

    def test_as_filed_at_never_leaks_a_later_restatement_backwards(self) -> None:
        versions = build_versions([known("100", "A-1", 0), known("120", "A-2", 90)])
        just_before = T0 + timedelta(days=90) - timedelta(seconds=1)
        at = T0 + timedelta(days=90)
        assert select_version(versions, QueryMode.AS_FILED_AT, just_before).value == 100  # type: ignore[union-attr]
        assert select_version(versions, QueryMode.AS_FILED_AT, at).value == 120  # type: ignore[union-attr]
        assert select_version(versions, QueryMode.AS_FILED_AT, T0 - timedelta(seconds=1)) is None

    def test_original_only_and_latest_known(self) -> None:
        versions = build_versions([known("100", "A-1", 0), known("120", "A-2", 90)])
        assert select_version(versions, QueryMode.ORIGINAL_ONLY).value == 100  # type: ignore[union-attr]
        assert select_version(versions, QueryMode.LATEST_KNOWN).value == 120  # type: ignore[union-attr]
        assert select_version([], QueryMode.LATEST_KNOWN) is None

    def test_as_filed_at_needs_an_aware_instant(self) -> None:
        versions = build_versions([known("100", "A-1", 0)])
        with pytest.raises(ValueError):
            select_version(versions, QueryMode.AS_FILED_AT)
        with pytest.raises(ValueError):
            select_version(versions, QueryMode.AS_FILED_AT, datetime(2026, 6, 1))

    def test_versions_are_built_one_key_at_a_time(self) -> None:
        other = KnownFact(
            FactKey("i1", "net_income", None, None, D(2026, 3, 31), "USD"),
            Decimal(1),
            "A-9",
            "z",
            T0,
        )
        with pytest.raises(ValueError, match="one fact key"):
            build_versions([known("100", "A-1", 0), other])
