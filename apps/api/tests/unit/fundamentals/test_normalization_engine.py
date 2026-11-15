"""M8 normalization engine and quarter derivation (M8.22, M8.28, M8.57-M8.58)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.normalization import engine
from trading_platform.fundamentals.normalization.derivations import FlowFact, derive_quarters
from trading_platform.fundamentals.normalization.engine import normalize
from trading_platform.fundamentals.normalization.mappings import NormalizationStatus
from trading_platform.fundamentals.normalization.periods import PeriodSemantics

T = datetime(2026, 1, 1, tzinfo=UTC)
Q1_END, Q2_END, Q3_END, FY_END = (
    date(2026, 3, 31),
    date(2026, 6, 30),
    date(2026, 9, 30),
    date(2026, 12, 31),
)
FY_START = date(2026, 1, 1)
ACC_Q1, ACC_Q2, ACC_Q3, ACC_K = "A-Q1", "A-Q2", "A-Q3", "A-K"
KNOWLEDGE = {
    ACC_Q1: T + timedelta(days=40),
    ACC_Q2: T + timedelta(days=130),
    ACC_Q3: T + timedelta(days=220),
    ACC_K: T + timedelta(days=400),
}


def raw(
    concept: str,
    value: str,
    accession: str,
    *,
    start: date | None,
    end: date,
    unit: str = "USD",
    taxonomy: str = "us-gaap",
    dimensions: dict[str, str] | None = None,
    custom: bool = False,
    fp: str | None = None,
) -> RawFinancialFact:
    return RawFinancialFact(
        source_fact_id=uuid.uuid4(),
        cik="0000320193",
        accession=accession,
        taxonomy=taxonomy,
        concept=concept,
        label=None,
        value_decimal=Decimal(value),
        value_text=None,
        unit=unit,
        start_date=start,
        end_date=end if start is not None else None,
        instant_date=end if start is None else None,
        dimensions=dimensions or {},
        is_custom_concept=custom,
        fiscal_year=2026,
        fiscal_period=fp,
    )


def flow(
    value: str,
    start: date,
    end: date,
    semantics: PeriodSemantics,
    *,
    metric: str = "revenue",
    unit: str = "USD",
    days: int = 0,
) -> FlowFact:
    return FlowFact(
        metric=metric,
        unit=unit,
        period_start=start,
        period_end=end,
        semantics=semantics,
        value=Decimal(value),
        source_fact_id=f"f-{semantics}-{end}-{metric}",
        accession="A",
        knowledge_start=T + timedelta(days=days),
    )


Q1 = flow("100", FY_START, Q1_END, PeriodSemantics.QUARTER_ONLY, days=40)
H1 = flow("210", FY_START, Q2_END, PeriodSemantics.YTD_2Q, days=130)
M9 = flow("330", FY_START, Q3_END, PeriodSemantics.YTD_3Q, days=220)
FY = flow("470", FY_START, FY_END, PeriodSemantics.ANNUAL, days=400)


class TestQuarterDerivation:
    def test_q2_q3_q4_are_derived_by_subtraction_with_provenance(self) -> None:
        result = derive_quarters([Q1, H1, M9, FY])
        by_end = {d.period_end: d for d in result.derived}
        q2, q3, q4 = by_end[Q2_END], by_end[Q3_END], by_end[FY_END]
        assert (q2.value, q3.value, q4.value) == (Decimal(110), Decimal(120), Decimal(140))
        assert (q2.period_start, q3.period_start, q4.period_start) == (
            date(2026, 4, 1),
            date(2026, 7, 1),
            date(2026, 10, 1),
        )
        assert (q2.formula, q3.formula, q4.formula) == (
            "YTD_2Q - Q1",
            "YTD_3Q - YTD_2Q",
            "ANNUAL - YTD_3Q",
        )
        assert q2.minuend is H1 and q2.subtrahend is Q1  # both operands are traceable

    def test_a_derived_value_is_knowable_only_once_both_operands_were(self) -> None:
        (q2,) = [d for d in derive_quarters([Q1, H1]).derived]
        assert q2.knowledge_start == T + timedelta(days=130)
        late_q1 = flow("100", FY_START, Q1_END, PeriodSemantics.QUARTER_ONLY, days=200)
        (later,) = derive_quarters([late_q1, H1]).derived
        assert later.knowledge_start == T + timedelta(days=200)

    def test_a_directly_reported_quarter_is_never_replaced(self) -> None:
        reported_q2 = flow("111", date(2026, 4, 1), Q2_END, PeriodSemantics.QUARTER_ONLY, days=130)
        result = derive_quarters([Q1, H1, reported_q2])
        assert result.derived == ()

    def test_a_missing_base_is_a_gap_not_a_guess(self) -> None:
        result = derive_quarters([H1, M9])  # no Q1: Q2 cannot be derived; Q3 can
        assert [d.period_end for d in result.derived] == [Q3_END]
        (gap,) = result.missing
        assert gap.flag == "MISSING_PRIOR_PERIOD" and gap.needed is PeriodSemantics.QUARTER_ONLY

    def test_only_currency_flows_are_additive(self) -> None:
        eps_q1 = flow("1.0", FY_START, Q1_END, PeriodSemantics.QUARTER_ONLY, unit="USD/shares")
        eps_h1 = flow("2.1", FY_START, Q2_END, PeriodSemantics.YTD_2Q, unit="USD/shares")
        shares_q1 = flow("9", FY_START, Q1_END, PeriodSemantics.QUARTER_ONLY, unit="shares")
        shares_h1 = flow("10", FY_START, Q2_END, PeriodSemantics.YTD_2Q, unit="shares")
        assert derive_quarters([eps_q1, eps_h1, shares_q1, shares_h1]).derived == ()

    def test_metrics_and_units_never_mix(self) -> None:
        other = flow("50", FY_START, Q1_END, PeriodSemantics.QUARTER_ONLY, metric="net_income")
        eur = flow("100", FY_START, Q1_END, PeriodSemantics.QUARTER_ONLY, unit="EUR")
        result = derive_quarters([other, eur, H1])
        assert result.derived == () and len(result.missing) == 1

    def test_a_derived_period_of_an_odd_length_is_flagged_not_created(self) -> None:
        short_q1 = flow("100", FY_START, date(2026, 2, 10), PeriodSemantics.QUARTER_ONLY)
        result = derive_quarters([short_q1, H1])
        assert result.derived == () and result.missing[0].flag == "UNUSUAL_DURATION"

    def test_input_order_does_not_change_the_result(self) -> None:
        forward = derive_quarters([Q1, H1, M9, FY])
        backward = derive_quarters([FY, M9, H1, Q1])
        assert forward == backward


def facts() -> list[RawFinancialFact]:
    return [
        raw("Revenues", "100", ACC_Q1, start=FY_START, end=Q1_END, fp="Q1"),
        raw("Revenues", "210", ACC_Q2, start=FY_START, end=Q2_END, fp="Q2"),  # six-month YTD
        raw("Revenues", "110", ACC_Q2, start=date(2026, 4, 1), end=Q2_END, fp="Q2"),  # 3 months
        raw("Revenues", "330", ACC_Q3, start=FY_START, end=Q3_END, fp="Q3"),
        raw("Assets", "5000", ACC_Q2, start=None, end=Q2_END, fp="Q2"),
    ]


class TestEngine:
    def test_the_same_label_carries_quarter_and_ytd_facts_apart(self) -> None:
        report = normalize("i1", facts(), KNOWLEDGE)
        q2_filing = [
            f for f in report.facts if f.accession == ACC_Q2 and f.value_origin == "REPORTED"
        ]
        semantics = {f.semantics for f in q2_filing if f.canonical_metric == "revenue"}
        assert semantics == {PeriodSemantics.QUARTER_ONLY, PeriodSemantics.YTD_2Q}
        assert all(f.filing_fiscal_period == "Q2" for f in q2_filing)  # the filing's label, kept

    def test_reported_facts_keep_their_provenance_and_knowledge_time(self) -> None:
        report = normalize("i1", facts(), KNOWLEDGE)
        assets = next(f for f in report.facts if f.canonical_metric == "total_assets")
        assert assets.value == Decimal(5000) and assets.semantics is PeriodSemantics.INSTANT
        assert assets.status is NormalizationStatus.NORMALIZED and assets.value_origin == "REPORTED"
        assert assets.mapping_version == "us-gaap-map-v1"
        assert assets.knowledge_start == KNOWLEDGE[ACC_Q2]
        assert len(assets.source_fact_ids) == 1 and assets.formula is None

    def test_a_q2_quarter_is_derived_only_when_it_was_not_reported(self) -> None:
        report = normalize("i1", facts(), KNOWLEDGE)
        assert not [
            f for f in report.facts if f.value_origin == "DERIVED" and f.period_end == Q2_END
        ]
        without_q2 = [f for f in facts() if f.start_date != date(2026, 4, 1)]
        derived = [
            f for f in normalize("i1", without_q2, KNOWLEDGE).facts if f.value_origin == "DERIVED"
        ]
        assert {(f.period_end, f.value) for f in derived} == {
            (Q2_END, Decimal(110)),
            (Q3_END, Decimal(120)),
        }
        q2 = next(f for f in derived if f.period_end == Q2_END)
        assert q2.status is NormalizationStatus.DERIVED and "DERIVED_QUARTER" in q2.flags
        assert q2.formula == "YTD_2Q - Q1" and len(q2.source_fact_ids) == 2
        assert q2.knowledge_start == KNOWLEDGE[ACC_Q2]

    def test_the_filed_facts_are_untouched_by_derivation(self) -> None:
        report = normalize("i1", facts(), KNOWLEDGE)
        ytd = next(f for f in report.facts if f.semantics is PeriodSemantics.YTD_2Q)
        assert ytd.value == Decimal(210) and ytd.value_origin == "REPORTED"

    def test_everything_excluded_is_accounted_for_with_its_reason(self) -> None:
        extra = [
            raw("RevenuesX", "5", ACC_Q2, start=FY_START, end=Q2_END, taxonomy="aapl", custom=True),
            raw(
                "Revenues",
                "7",
                ACC_Q2,
                start=FY_START,
                end=Q2_END,
                dimensions={"Axis": "Member"},
            ),
            raw("SomethingNew", "1", ACC_Q2, start=FY_START, end=Q2_END),
            raw("Revenues", "9", ACC_Q2, start=FY_START, end=Q2_END, unit="shares"),
        ]
        report = normalize("i1", extra, KNOWLEDGE)
        assert report.facts == []
        assert sorted(e.status.value for e in report.excluded) == [
            "CUSTOM_TAG_REVIEW",
            "DIMENSIONED_EXCLUDED",
            "UNIT_MISMATCH",
            "UNMAPPED",
        ]
        counts = report.status_counts()
        assert counts["UNMAPPED"] == 1 and sum(counts.values()) == 4

    def test_a_fact_whose_filing_time_is_unknown_is_never_normalized(self) -> None:
        orphan = raw("Assets", "1", "A-UNKNOWN", start=None, end=Q2_END)
        report = normalize("i1", [orphan], KNOWLEDGE)
        assert report.facts == [] and report.unanchored == [str(orphan.source_fact_id)]

    def test_conflicting_values_in_one_filing_are_ambiguous_with_no_value(self) -> None:
        a = raw("Revenues", "100", ACC_Q1, start=FY_START, end=Q1_END)
        b = raw("Revenues", "999", ACC_Q1, start=FY_START, end=Q1_END)
        report = normalize("i1", [a, b], KNOWLEDGE)
        (fact,) = report.facts
        assert fact.status is NormalizationStatus.AMBIGUOUS and fact.value is None
        assert set(fact.source_fact_ids) == {str(a.source_fact_id), str(b.source_fact_id)}
        assert "DUPLICATE_CONTEXT" in fact.flags

    def test_every_kind_of_fact_gets_a_new_identity_under_a_new_mapping_version(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Reprocessing adds rows beside the old ones (ADR-0024), so the id of EVERY normalized fact
        must change with the mapping version: a reading whose id did not would hit the primary key,
        be skipped, and be missing from the new version's view."""

        a = raw("Revenues", "100", ACC_Q1, start=FY_START, end=Q1_END)
        b = raw("Revenues", "999", ACC_Q1, start=FY_START, end=Q1_END)  # ambiguous with a
        q1 = raw("Revenues", "10", "A-X", start=FY_START, end=Q1_END)
        h1 = raw("Revenues", "25", "A-X", start=FY_START, end=Q2_END)  # derives Q2 = 15
        known = {**KNOWLEDGE, "A-X": T + timedelta(days=130)}
        facts = [
            a,
            b,
            q1,
            h1,
        ]  # the SAME raw facts under both versions, so only the version differs

        def ids_by_kind(version: str) -> dict[NormalizationStatus, set[uuid.UUID]]:
            monkeypatch.setattr(engine, "MAPPING_VERSION", version)
            out: dict[NormalizationStatus, set[uuid.UUID]] = {}
            for fact in engine.normalize("i1", facts, known).facts:
                out.setdefault(fact.status, set()).add(fact.normalized_fact_id)
            return out

        v1, v2 = ids_by_kind("map-v1"), ids_by_kind("map-v2")
        assert (
            set(v1)
            == set(v2)
            >= {
                NormalizationStatus.AMBIGUOUS,
                NormalizationStatus.NORMALIZED,
                NormalizationStatus.DERIVED,
            }
        )  # the scenario really covers all three kinds
        for kind, first in v1.items():
            assert first.isdisjoint(v2[kind]), f"{kind} keeps its id across mapping versions"

    def test_the_same_input_always_gets_the_same_identity(self) -> None:
        a = raw("Revenues", "100", ACC_Q1, start=FY_START, end=Q1_END)
        b = raw("Revenues", "999", ACC_Q1, start=FY_START, end=Q1_END)
        first = engine.normalize("i1", [a, b], KNOWLEDGE).facts[0].normalized_fact_id
        again = engine.normalize("i1", [a, b], KNOWLEDGE).facts[0].normalized_fact_id
        assert first == again

    def test_a_restated_comparative_in_a_later_filing_is_a_separate_fact(self) -> None:
        original = raw("Revenues", "100", ACC_Q1, start=FY_START, end=Q1_END)
        restated = raw("Revenues", "95", ACC_K, start=FY_START, end=Q1_END)
        report = normalize("i1", [original, restated], KNOWLEDGE, amended_accessions=frozenset())
        values = {(f.accession, f.value) for f in report.facts}
        assert values == {(ACC_Q1, Decimal(100)), (ACC_K, Decimal(95))}

    def test_amended_filings_are_flagged_and_capex_takes_the_canonical_sign(self) -> None:
        capex = raw(
            "PaymentsToAcquirePropertyPlantAndEquipment", "40", ACC_K, start=FY_START, end=FY_END
        )
        report = normalize("i1", [capex], KNOWLEDGE, amended_accessions=frozenset({ACC_K}))
        (fact,) = report.facts
        assert fact.canonical_metric == "capital_expenditures" and fact.value == Decimal(-40)
        assert "AMENDED_FILING" in fact.flags and fact.semantics is PeriodSemantics.ANNUAL

    def test_an_unusual_duration_is_flagged(self) -> None:
        odd = raw("Revenues", "5", ACC_Q1, start=FY_START, end=date(2026, 2, 15))
        (fact,) = normalize("i1", [odd], KNOWLEDGE).facts
        assert "UNUSUAL_DURATION" in fact.flags and fact.semantics is PeriodSemantics.UNCLASSIFIED

    def test_ids_are_deterministic_so_a_rerun_creates_no_duplicates(self) -> None:
        data = facts()
        first = {f.normalized_fact_id for f in normalize("i1", data, KNOWLEDGE).facts}
        again = {
            f.normalized_fact_id for f in normalize("i1", list(reversed(data)), KNOWLEDGE).facts
        }
        assert first == again and len(first) == len(normalize("i1", data, KNOWLEDGE).facts)

    def test_eps_is_normalized_but_never_derived(self) -> None:
        eps = [
            raw(
                "EarningsPerShareBasic",
                "1.00",
                ACC_Q1,
                start=FY_START,
                end=Q1_END,
                unit="USD/shares",
            ),
            raw(
                "EarningsPerShareBasic",
                "2.10",
                ACC_Q2,
                start=FY_START,
                end=Q2_END,
                unit="USD/shares",
            ),
        ]
        report = normalize("i1", eps, KNOWLEDGE)
        assert {f.canonical_metric for f in report.facts} == {"basic_eps"}
        assert all(f.value_origin == "REPORTED" for f in report.facts)
