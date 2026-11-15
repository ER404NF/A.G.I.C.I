"""The normalization review queue (M8.78): what the normalizer could not decide, grouped."""

from __future__ import annotations

from datetime import date

from tests.unit.fundamentals.test_normalization_engine import (
    ACC_Q1,
    ACC_Q2,
    FY_START,
    KNOWLEDGE,
    Q1_END,
    Q2_END,
    raw,
)
from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.normalization.engine import normalize
from trading_platform.fundamentals.normalization.review import (
    MAX_EXAMPLES,
    ReviewItem,
    ReviewKind,
    build_review,
)


def review(facts: list[RawFinancialFact]) -> list[ReviewItem]:
    return build_review(facts, normalize("i1", facts, KNOWLEDGE))


def test_a_custom_tag_is_a_new_concept_to_review_never_matched_to_a_standard_one() -> None:
    custom = raw("AppleSpecificMeasure", "7", ACC_Q2, start=FY_START, end=Q2_END, taxonomy="aapl")
    custom_two = raw(
        "AppleSpecificMeasure", "8", ACC_Q1, start=FY_START, end=Q1_END, taxonomy="aapl"
    )
    for fact in (custom, custom_two):
        object.__setattr__(fact, "is_custom_concept", True)
    (item,) = review([custom, custom_two])
    assert item.kind is ReviewKind.NEW_CUSTOM_CONCEPT
    assert item.subject == "aapl:AppleSpecificMeasure" and item.count == 2
    assert item.unit == "USD"


def test_a_standard_concept_with_no_rule_is_listed_biggest_first() -> None:
    facts = [
        raw("GoodwillImpairmentLoss", "1", ACC_Q1, start=FY_START, end=Q1_END),
        raw("GoodwillImpairmentLoss", "2", ACC_Q2, start=FY_START, end=Q2_END),
        raw("GoodwillImpairmentLoss", "3", ACC_Q2, start=date(2026, 4, 1), end=Q2_END),
        raw("RareConcept", "9", ACC_Q1, start=FY_START, end=Q1_END),
    ]
    items = review(facts)
    assert [(i.kind, i.subject, i.count) for i in items] == [
        (ReviewKind.UNMAPPED_CONCEPT, "us-gaap:GoodwillImpairmentLoss", 3),
        (ReviewKind.UNMAPPED_CONCEPT, "us-gaap:RareConcept", 1),
    ]


def test_a_mapped_concept_in_the_wrong_unit_is_a_unit_mismatch() -> None:
    (item,) = review([raw("Revenues", "5", ACC_Q1, start=FY_START, end=Q1_END, unit="shares")])
    assert (item.kind, item.subject, item.unit) == (
        ReviewKind.UNIT_MISMATCH,
        "us-gaap:Revenues",
        "shares",
    )


def test_conflicting_values_are_an_ambiguous_candidate_named_by_metric() -> None:
    a = raw("Revenues", "100", ACC_Q1, start=FY_START, end=Q1_END)
    b = raw("Revenues", "999", ACC_Q1, start=FY_START, end=Q1_END)
    (item,) = review([a, b])
    assert (item.kind, item.subject, item.count) == (ReviewKind.AMBIGUOUS_CANDIDATE, "revenue", 1)


def test_an_odd_duration_and_a_wrong_period_type_are_period_anomalies() -> None:
    odd = raw("Revenues", "5", ACC_Q1, start=FY_START, end=date(2026, 2, 10))  # 41 days
    duration_for_a_balance = raw("Assets", "5", ACC_Q1, start=FY_START, end=Q1_END)
    items = review([odd, duration_for_a_balance])
    assert {(i.kind, i.subject) for i in items} == {
        (ReviewKind.PERIOD_ANOMALY, "revenue"),  # flagged UNUSUAL_DURATION
        (ReviewKind.PERIOD_ANOMALY, "us-gaap:Assets"),  # PERIOD_MISMATCH
    }


def test_segment_facts_are_not_review_items() -> None:
    segment = raw(
        "Revenues", "5", ACC_Q1, start=FY_START, end=Q1_END, dimensions={"Segment": "Cloud"}
    )
    assert review([segment]) == []


def test_a_clean_pass_has_nothing_to_review() -> None:
    clean = raw("Revenues", "100", ACC_Q1, start=FY_START, end=Q1_END)
    assert review([clean]) == []


def test_examples_say_where_to_look_and_are_capped() -> None:
    facts = [
        raw("Mystery", str(i), ACC_Q1, start=date(2026, 1, 1 + i), end=Q1_END)
        for i in range(MAX_EXAMPLES + 3)
    ]
    (item,) = review(facts)
    assert item.count == MAX_EXAMPLES + 3 and len(item.examples) == MAX_EXAMPLES
    assert item.examples[0].startswith(f"{ACC_Q1} 2026-01-")


def test_kinds_come_in_a_fixed_order() -> None:
    facts = [
        raw("Mystery", "1", ACC_Q1, start=FY_START, end=Q1_END),
        raw("Revenues", "5", ACC_Q1, start=FY_START, end=Q1_END, unit="shares"),
        raw("Revenues", "100", ACC_Q2, start=FY_START, end=Q2_END),
        raw("Revenues", "999", ACC_Q2, start=FY_START, end=Q2_END),
    ]
    assert [i.kind for i in review(facts)] == [
        ReviewKind.UNMAPPED_CONCEPT,
        ReviewKind.AMBIGUOUS_CANDIDATE,
        ReviewKind.UNIT_MISMATCH,
    ]
