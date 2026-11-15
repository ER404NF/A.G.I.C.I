"""The citation verifier (M10.37-M10.40): what the application accepts of an answer."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from trading_platform.assistant.evidence import Citable, EvidenceLedger
from trading_platform.assistant.verifier import (
    AFTER_AS_OF,
    GENERAL_MARKER,
    INSUFFICIENT_EVIDENCE,
    UNCITED_CLAIM,
    UNKNOWN_CITATION,
    cited_ids,
    sentences,
    verify_answer,
)

AS_OF = datetime(2026, 5, 5, 12, 0, tzinfo=UTC)


def book(*specs: dict[str, Any]) -> EvidenceLedger:
    """A ledger holding one entry per spec, E1, E2 ..., with the times each spec gives."""

    def extractor(body: Any) -> list[Citable]:
        return [
            Citable(
                ("items", i),
                spec.get("type", "news_item"),
                spec.get("id", f"obj-{i}"),
                title=spec.get("title", f"Title {i}"),
                publisher=spec.get("publisher", "Reuters"),
                source_url=spec.get("url", f"https://example.com/{i}"),
                locator=spec.get("locator"),
                published_at=spec.get("published_at"),
                first_observed_at=spec.get("first_observed_at"),
            )
            for i, spec in enumerate(body["items"])
        ]

    ledger = EvidenceLedger({"tool": extractor})
    ledger.tag("tool", "call-1", json.dumps({"items": [{} for _ in specs]}))
    # the extractor above read specs through closure over `body`; rebuild with the real specs
    real = EvidenceLedger({"tool": lambda body: extractor({"items": list(specs)})})
    real.tag("tool", "call-1", json.dumps({"items": [{} for _ in specs]}))
    return real


# ---- reading the markers ------------------------------------------------------------------------


def test_the_ids_are_listed_once_each_in_order_of_first_use() -> None:
    assert cited_ids("A [E2] and B [E1][E2], then [E10].") == ["E2", "E1", "E10"]
    assert cited_ids("nothing cited") == []


@pytest.mark.parametrize(
    "text",
    ["[e1]", "[E]", "E1", "[E1a]", "[E-1]", "[ E1 ]", "(E1)", "[F1]", "[E1.5]", "[[E]1]"],
)
def test_only_the_exact_marker_counts(text: str) -> None:
    assert cited_ids(text) == []


def test_a_marker_inside_other_brackets_still_counts() -> None:
    assert cited_ids("see (the filing [E3])") == ["E3"]


def test_sentences_split_after_a_stop_and_keep_decimals_whole() -> None:
    parts = sentences("The price was 47.5 today. It rose! Did it? Yes.")
    assert parts == ["The price was 47.5 today.", "It rose!", "Did it?", "Yes."]


def test_a_marker_after_the_stop_belongs_to_the_sentence_before_it() -> None:
    assert sentences("Revenue was 95. [E1] Costs fell.") == ["Revenue was 95 [E1].", "Costs fell."]
    assert sentences("A 1. [E1][E2] B 2. [general] C") == ["A 1 [E1][E2].", "B 2 [general].", "C"]


def test_each_line_is_its_own_sentence_and_list_markers_are_not_sentences() -> None:
    text = "- first\n\n  - second one. And more\n1. numbered\n12) also"
    assert sentences(text) == ["first", "second one.", "And more", "numbered", "also"]


def test_a_closing_quote_or_bracket_stays_with_its_sentence() -> None:
    assert sentences('He said "up 5%." Then it fell (a lot.) Done') == [
        'He said "up 5%."',
        "Then it fell (a lot.)",
        "Done",
    ]


# ---- citations ----------------------------------------------------------------------------------


def test_a_good_answer_is_ok_and_its_citations_come_from_the_ledger() -> None:
    published = datetime(2026, 5, 5, 8, 0, tzinfo=UTC)
    seen = datetime(2026, 5, 5, 8, 5, tzinfo=UTC)
    ledger = book(
        {
            "id": "news:a@1",
            "title": "Apple reports",
            "publisher": "Reuters",
            "url": "https://example.com/a",
            "locator": "para 2",
            "published_at": published,
            "first_observed_at": seen,
            "type": "news_item",
        },
        {
            "id": "fact:f1",
            "title": "revenue",
            "publisher": "SEC 10-Q",
            "url": None,
            "type": "fundamental",
        },
    )
    check = verify_answer(
        "Apple reported on May 5 [E2][E1]. Revenue was 95 [E2].", ledger, as_of=None
    )
    assert check.ok and check.problems == ()
    assert check.evidence_ids == ("E2", "E1")
    first, second = check.citations
    assert (first.citation_id, first.evidence_id, first.source_type) == ("C1", "E2", "fundamental")
    assert (second.citation_id, second.evidence_id) == ("C2", "E1")
    assert second.source_object_id == "news:a@1" and second.title == "Apple reports"
    assert second.publisher == "Reuters" and second.source_url == "https://example.com/a"
    assert second.locator == "para 2"
    assert (second.published_at, second.first_observed_at) == (published, seen)
    assert first.source_url is None


def test_an_answer_that_cites_nothing_and_states_nothing_is_ok() -> None:
    check = verify_answer("I can look at the news if you like.", book({}), as_of=None)
    assert check.ok and check.citations == ()


def test_an_id_the_ledger_never_issued_is_a_problem_and_not_a_citation() -> None:
    check = verify_answer("Revenue was 95 [E1] and 99 [E999].", book({}), as_of=None)
    assert [(p.code, p.detail) for p in check.problems] == [(UNKNOWN_CITATION, "E999")]
    assert check.evidence_ids == ("E1",) and not check.ok


def test_every_unknown_id_is_reported() -> None:
    check = verify_answer("a [E7] b [E8] c [E7]", book({}), as_of=None)
    assert [(p.code, p.detail) for p in check.problems] == [
        (UNKNOWN_CITATION, "E7"),
        (UNKNOWN_CITATION, "E8"),
    ]


def test_a_source_that_became_known_after_the_replay_time_is_a_problem() -> None:
    later = AS_OF + timedelta(seconds=1)
    ledger = book(
        {"published_at": later},
        {"first_observed_at": later},
        {"published_at": AS_OF, "first_observed_at": AS_OF},
        {},
    )
    check = verify_answer("a [E1] b [E2] c [E3] d [E4]", ledger, as_of=AS_OF)
    assert [(p.code, p.detail) for p in check.problems] == [
        (AFTER_AS_OF, "E1"),
        (AFTER_AS_OF, "E2"),
    ]
    assert check.evidence_ids == ("E3", "E4")


def test_the_replay_time_is_not_checked_outside_a_replay() -> None:
    ledger = book({"published_at": AS_OF + timedelta(days=400)})
    assert verify_answer("a [E1]", ledger, as_of=None).ok


def test_citation_numbers_follow_the_answer_not_the_ledger() -> None:
    ledger = book({}, {}, {})
    check = verify_answer("x [E3] y [E1]", ledger, as_of=None)
    assert [(c.citation_id, c.evidence_id) for c in check.citations] == [("C1", "E3"), ("C2", "E1")]


def test_a_rejected_citation_does_not_use_up_a_citation_number() -> None:
    ledger = book({"published_at": AS_OF + timedelta(days=1)}, {})
    check = verify_answer("x [E1] y [E2]", ledger, as_of=AS_OF)
    assert [(c.citation_id, c.evidence_id) for c in check.citations] == [("C1", "E2")]


# ---- statements that need evidence --------------------------------------------------------------


def test_a_sentence_with_a_number_and_no_citation_is_a_problem() -> None:
    check = verify_answer("Revenue was 95 last quarter.", book({}), as_of=None)
    [problem] = check.problems
    assert problem.code == UNCITED_CLAIM and problem.detail == "Revenue was 95 last quarter."


@pytest.mark.parametrize(
    "text",
    [
        "It costs $5",
        "It costs €5",
        "It costs £5",
        "It costs ¥5",
        "Up five percent: 5%",
        "In 2026 it grew",
        "The 10-K says so",
        "- 95 is the value",
        "Version 2 shipped",
        "Zero is 0",
        "Nine is 9",
        "Eastern digits " + chr(0x0665),
    ],
)
def test_a_figure_of_any_kind_needs_evidence(text: str) -> None:
    assert [p.code for p in verify_answer(text, book({}), as_of=None).problems] == [UNCITED_CLAIM]


@pytest.mark.parametrize(
    "text",
    [
        "1. First check the news",
        "12) Then the chart",
        "- A bullet with words only",
        "* Another one",
        "• Dotted",
        "Revenue grew strongly",
        "The stock looks expensive",
        "I don't have enough data",
    ],
)
def test_a_sentence_with_no_figure_needs_nothing(text: str) -> None:
    assert verify_answer(text, book({}), as_of=None).ok


def test_a_citation_satisfies_the_sentence_it_is_in() -> None:
    assert verify_answer("Revenue was 95 [E1].", book({}), as_of=None).ok
    assert verify_answer("Revenue was 95. [E1]", book({}), as_of=None).ok
    assert verify_answer("- 95 is the value [E1]", book({}), as_of=None).ok


def test_a_citation_does_not_cover_the_next_sentence() -> None:
    check = verify_answer("Revenue was 95 [E1]. Profit was 12.", book({}), as_of=None)
    assert [(p.code, p.detail) for p in check.problems] == [(UNCITED_CLAIM, "Profit was 12.")]


def test_a_general_explanation_may_say_so_instead_of_citing() -> None:
    text = f"RSI is bounded between 0 and 100 {GENERAL_MARKER}."
    assert verify_answer(text, book({}), as_of=None).ok
    assert GENERAL_MARKER == "[general]"


def test_the_digits_of_a_marker_are_not_a_figure() -> None:
    assert verify_answer("[E1] shows it", book({}), as_of=None).ok
    assert verify_answer(f"{GENERAL_MARKER} Momentum matters", book({}), as_of=None).ok


def test_only_the_uncited_sentences_are_reported_and_long_ones_are_cut() -> None:
    long = "x" * 300 + " 5."
    text = f"Good 1 [E1]. Bad 2. {long} Good 3 [E1]."
    check = verify_answer(text, book({}), as_of=None)
    assert [p.code for p in check.problems] == [UNCITED_CLAIM, UNCITED_CLAIM]
    assert check.problems[0].detail == "Bad 2."
    assert len(check.problems[1].detail) == 200


def test_a_made_up_citation_does_not_also_count_as_an_uncited_claim() -> None:
    check = verify_answer("Revenue was 95 [E9].", book({}), as_of=None)
    assert [p.code for p in check.problems] == [UNKNOWN_CITATION]


def test_the_problem_codes_are_stable_names() -> None:
    assert (UNKNOWN_CITATION, AFTER_AS_OF, UNCITED_CLAIM) == (
        "UNKNOWN_CITATION",
        "AFTER_AS_OF",
        "UNCITED_CLAIM",
    )


def test_a_marker_after_a_closing_quote_covers_that_sentence_and_not_the_next() -> None:
    text = 'He said "up 5%." [E1] Then it fell 6 points.'
    assert sentences(text) == ['He said "up 5% [E1]."', "Then it fell 6 points."]
    check = verify_answer(text, book({}), as_of=None)
    assert [(p.code, p.detail) for p in check.problems] == [
        (UNCITED_CLAIM, "Then it fell 6 points.")
    ]


def test_a_general_marker_after_the_stop_covers_the_sentence_before_it() -> None:
    assert verify_answer("RSI is bounded by 0 and 100. [general] Next.", book({}), as_of=None).ok
    check = verify_answer("Fine. [general] Then 6 happened.", book({}), as_of=None)
    assert [p.detail for p in check.problems] == ["Then 6 happened."]


def test_a_dotted_bullet_is_not_a_sentence() -> None:
    text = chr(0x2022) + " first" + chr(10) + chr(0x2022) + " second"
    assert sentences(text) == ["first", "second"]


def test_the_message_for_an_answer_that_cannot_be_supported_is_fixed() -> None:
    assert INSUFFICIENT_EVIDENCE == "I don't have enough verified project data to answer that."
