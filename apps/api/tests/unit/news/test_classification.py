"""Typing publisher items from what their source says (M9.20), against real headlines.

The headlines below were read off the live Federal Reserve and ECB feeds (2026-10). The rules are
narrow on purpose, so as much of this file is about what must NOT be typed as what must.
"""

# ruff: noqa: E501  (real headlines keep their real length)

from __future__ import annotations

import re

import pytest

from trading_platform.news import classification
from trading_platform.news.classification import Rule, classify
from trading_platform.news.taxonomy import Confidence, EventType

R = EventType


@pytest.mark.parametrize(
    ("source", "title", "expected", "rule"),
    [
        (
            "fed_press",
            "Federal Reserve issues FOMC statement",
            R.CENTRAL_BANK_RATE_DECISION,
            "fed.fomc_statement",
        ),
        (
            "fed_press",
            "Minutes of the Federal Open Market Committee, September 15-16, 2026",
            R.CENTRAL_BANK_MINUTES,
            "fed.fomc_minutes",
        ),
        (
            "fed_press",
            "Minutes of the Federal Open Market Committee, July 28–29, 2026",
            R.CENTRAL_BANK_MINUTES,
            "fed.fomc_minutes",
        ),
        (
            "fed_press",
            "Minutes of the Board's discount rate meetings on August 17, September 9, and September 16, 2026",
            R.CENTRAL_BANK_MINUTES,
            "fed.discount_rate_minutes",
        ),
        (
            "fed_press",
            "Minutes of the Board’s discount rate meeting on April 20 and 29, 2026",
            R.CENTRAL_BANK_MINUTES,
            "fed.discount_rate_minutes",
        ),
        (
            "fed_press",
            "Federal Reserve Board announces enforcement action against American Express Company",
            R.LEGAL_REGULATORY,
            "fed.enforcement_action",
        ),
        (
            "fed_press",
            "Federal Reserve Board announces termination of enforcement actions with Gardner Bancshares, Inc.",
            R.LEGAL_REGULATORY,
            "fed.enforcement_action",
        ),
        (
            "ecb_press",
            "Meeting of 9-10 September 2026",
            R.CENTRAL_BANK_MINUTES,
            "ecb.meeting_account",
        ),
        (
            "ecb_press",
            "Euro area bank interest rate statistics: August 2026",
            R.OTHER_MACRO_RELEASE,
            "ecb.statistical_release",
        ),
        (
            "ecb_press",
            "Households and non-financial corporations in the euro area: second quarter of 2026",
            R.OTHER_MACRO_RELEASE,
            "ecb.statistical_release",
        ),
        (
            "ecb_press",
            "Euro area quarterly balance of payments and international investment position: second quarter of 2026",
            R.OTHER_MACRO_RELEASE,
            "ecb.statistical_release",
        ),
    ],
)
def test_a_real_headline_of_a_known_shape_is_typed_by_its_rule_and_marked_inferred(
    source: str, title: str, expected: EventType, rule: str
) -> None:
    result = classify(source, title)
    assert result is not None
    assert (result.event_type, result.rule, result.confidence) == (
        expected,
        rule,
        Confidence.INFERRED,
    )


@pytest.mark.parametrize(
    ("source", "title"),
    [
        # real headlines that no rule should claim
        (
            "fed_press",
            "Federal Reserve Board and Federal Open Market Committee release economic projections "
            "from the September 15-16 FOMC meeting",
        ),
        (
            "fed_press",
            "Federal Reserve Board announces approval of application by Isabella Bank Corporation",
        ),
        (
            "fed_press",
            "Federal Reserve Board finalizes changes to enhance the transparency and public "
            "accountability of its stress test",
        ),
        ("fed_press", "Federal Reserve announces the leadership and objectives of its task forces"),
        (
            "fed_press",
            "Agencies publish resolution plan feedback letters for 15 banking organizations",
        ),
        ("ecb_press", "Christine Lagarde: IMFC Statement"),
        ("ecb_press", "Piero Cipollone: Interview with Corriere della Sera"),
        (
            "ecb_press",
            "Results of the September 2026 survey on credit terms and conditions in euro-denominated "
            "securities financing and OTC derivatives markets",
        ),
        # near misses: close to a rule, but not the thing the rule is about
        ("fed_press", "Federal Reserve issues FOMC statement on implementation"),
        ("fed_press", "Comment on the Minutes of the Federal Open Market Committee"),
        ("ecb_press", "The meeting of 9-10 September 2026"),
        (
            "fed_press",
            "Agencies issue a statement on the enforcement of the Community Reinvestment Act",
        ),
        ("ecb_press", "Euro area outlook: a view for 2026 and beyond"),
        # a rule belongs to its own source
        ("ecb_press", "Federal Reserve issues FOMC statement"),
        ("fed_press", "Meeting of 9-10 September 2026"),
        ("fed_press", "Euro area bank interest rate statistics: August 2026"),
        ("unknown_source", "Federal Reserve issues FOMC statement"),
        ("fed_press", ""),
    ],
)
def test_what_no_rule_supports_is_left_untyped_not_filed_under_other(
    source: str, title: str
) -> None:
    assert classify(source, title) is None


def test_a_feed_that_says_what_it_carries_gives_the_type_from_the_source_itself() -> None:
    primary = classify(
        "fed_speeches",
        "Bowman, Supervisory Modernization After Silicon Valley Bank",
        feed_default="CENTRAL_BANK_SPEECH",
        authority_class="PRIMARY_CENTRAL_BANK",
    )
    assert primary is not None
    assert (primary.event_type, primary.rule, primary.confidence) == (
        R.CENTRAL_BANK_SPEECH,
        "feed_default:CENTRAL_BANK_SPEECH",
        Confidence.STRUCTURED_PRIMARY,
    )
    # from a publisher that is not a primary source it is only what that publisher reports
    reported = classify(
        "paper",
        "Markets today",
        feed_default="GENERAL_COMPANY_NEWS",
        authority_class="NEWS_PUBLISHER",
    )
    assert reported is not None and reported.confidence is Confidence.REPORTED


def test_when_the_feed_and_a_headline_rule_disagree_the_feed_wins_and_says_so() -> None:
    result = classify(
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed_default="INFLATION_RELEASE",
        authority_class="PRIMARY_CENTRAL_BANK",
    )
    assert result is not None
    assert result.event_type is R.INFLATION_RELEASE  # the higher rung
    assert "fed.fomc_statement says CENTRAL_BANK_RATE_DECISION" in result.rule  # not lost
    # agreement needs no note
    same = classify(
        "fed_press",
        "Federal Reserve issues FOMC statement",
        feed_default="CENTRAL_BANK_RATE_DECISION",
        authority_class="PRIMARY_CENTRAL_BANK",
    )
    assert same is not None and same.rule == "feed_default:CENTRAL_BANK_RATE_DECISION"


def test_two_rules_that_disagree_about_one_headline_type_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        classification,
        "RULES",
        (
            Rule("a", "s", re.compile("x"), R.CENTRAL_BANK_SPEECH),
            Rule("b", "s", re.compile("x"), R.CENTRAL_BANK_MINUTES),
        ),
    )
    assert classify("s", "x") is None
    monkeypatch.setattr(
        classification,
        "RULES",
        (
            Rule("a", "s", re.compile("x"), R.CENTRAL_BANK_SPEECH),
            Rule("b", "s", re.compile("x"), R.CENTRAL_BANK_SPEECH),
        ),
    )
    agreed = classify("s", "x")
    assert agreed is not None and agreed.event_type is R.CENTRAL_BANK_SPEECH


def test_every_rule_names_a_taxonomy_type_and_has_a_unique_id() -> None:
    ids = [r.rule_id for r in classification.RULES]
    assert len(ids) == len(set(ids))
    assert all(isinstance(r.event_type, EventType) for r in classification.RULES)
