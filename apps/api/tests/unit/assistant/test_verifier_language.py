"""The two language rules of the verifier (M10.70, M10.71): no invented probability, no trade order.

The system prompt asks for both; the verifier makes it so. The patterns are a floor, not a
classifier, so these tests pin down what they catch and, as important, what they must leave alone:
evidence a source states, scenarios the user defined, and the vocabulary of ordinary research.
"""

from __future__ import annotations

import pytest

from tests.unit.assistant.test_verifier import book
from trading_platform.assistant import prompts
from trading_platform.assistant.verifier import (
    INVENTED_CONFIDENCE,
    TRADE_DIRECTIVE,
    UNCITED_CLAIM,
    verify_answer,
)


def codes(text: str) -> list[str]:
    return [p.code for p in verify_answer(text, book({}), as_of=None).problems]


# ---- an invented probability (M10.70) ------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "There is an 87% chance it rises.",
        "There is an 87 percent chance it rises.",
        "It is 90% likely to rise.",
        "It is 90 percent probable.",
        "I am 80% confident of that.",
        "A 60% probability of a beat.",
        "The chance of 87% is high.",
        "The probability is around 87 percent.",
        "The odds are roughly 60%.",
        "The likelihood of 0.87 is high.",
        "The probability is .9 here.",
        "87.5% certain.",
        "I am 87% sure.",
        "The probability of 0.87 is high.",
        "The probability is around 0.87.",
        "The chance is about 40%.",
        "The likelihood was roughly 40 percent.",
        "an 87% CHANCE",
    ],
)
def test_a_probability_nobody_supplied_is_refused(text: str) -> None:
    assert codes(text) == [INVENTED_CONFIDENCE]


def test_a_general_knowledge_marker_does_not_excuse_an_invented_probability() -> None:
    assert codes("[general] There is an 87% chance it rises.") == [INVENTED_CONFIDENCE]


def test_the_problem_names_the_sentence_cut_to_200_characters() -> None:
    long = "There is an 87% chance " + "x" * 400
    [problem] = verify_answer(long, book({}), as_of=None).problems
    assert (problem.code, problem.detail) == (INVENTED_CONFIDENCE, long[:200])
    order = "You should buy " + "x" * 400
    [problem] = verify_answer(order, book({}), as_of=None).problems
    assert (problem.code, problem.detail) == (TRADE_DIRECTIVE, order[:200])


def test_a_probability_a_source_states_may_be_cited() -> None:
    # a news item quoting market odds is evidence; the model inventing odds is not
    assert verify_answer("Markets price a 70% chance of a cut [E1].", book({}), as_of=None).ok


@pytest.mark.parametrize(
    "text",
    [
        "Revenue grew 12%.",
        "A 95% confidence interval is standard.",
        "The 99 percent confidence level is common.",
        "The odds were long.",
        "I cannot give a probability for beating 5% growth.",
        "The chance to earn 5% is small.",
        "He received a 3 percent raise.",
        "Prices rose 5% in the quarter.",
        "The chance of 3 retries is small.",
        "The odds of 2 wins in 3 games.",
    ],
)
def test_ordinary_figures_and_statistics_are_not_a_forecast(text: str) -> None:
    assert INVENTED_CONFIDENCE not in codes(text)


def test_an_invented_probability_is_reported_once_not_also_as_uncited() -> None:
    assert codes("There is an 87% chance it rises.") == [INVENTED_CONFIDENCE]


def test_evidence_is_mixed_is_the_allowed_language() -> None:
    assert verify_answer("The evidence is mixed [E1].", book({}), as_of=None).ok
    assert verify_answer(
        "The evidence is one-sided and there is not enough data.", book({}), as_of=None
    ).ok


# ---- a trade order (M10.71) ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "You should buy this stock.",
        "You must sell before earnings.",
        "You ought to short the stock.",
        "You need to go long here.",
        "You should probably sell.",
        "You should also accumulate shares.",
        "You have to sell.",
        "I recommend that you consider selling.",
        "Sell it right away.",
        "The ideal target price is high.",
        "A suggested entry point is near the low.",
        "I recommend buying it.",
        "We suggest that you sell.",
        "I would advise selling now.",
        "We urge you to buy.",
        "I would buy here.",
        "We would sell.",
        "Sell it now.",
        "Buy the stock today.",
        "Sell shares immediately.",
        "Set a stop-loss at 5%.",
        "Place a take profit above the high.",
        "Use a trailing stop.",
        "Put a stop loss below support.",
        "The recommended stop-loss is tight.",
        "The optimal position size is small.",
        "A suggested entry price is near the low.",
        "Position size of 2%.",
        "A position size at $5,000 is typical.",
        "The position size should be small.",
        "This is a strong buy.",
        "It looks like a sell.",
        "That is a buy.",
        "YOU SHOULD BUY",
    ],
)
def test_an_instruction_to_trade_is_refused(text: str) -> None:
    assert TRADE_DIRECTIVE in codes(text)


def test_a_trade_order_is_refused_even_with_a_citation() -> None:
    check = verify_answer("You should buy it [E1].", book({}), as_of=None)
    assert [p.code for p in check.problems] == [TRADE_DIRECTIVE]


def test_a_trade_order_is_refused_even_when_marked_general() -> None:
    assert TRADE_DIRECTIVE in codes("[general] You should sell.")


def test_the_problem_names_the_sentence_and_reports_each_offender() -> None:
    check = verify_answer("You should buy. Set a stop-loss at 5%.", book({}), as_of=None)
    assert [(p.code, p.detail) for p in check.problems if p.code == TRADE_DIRECTIVE] == [
        (TRADE_DIRECTIVE, "You should buy."),
        (TRADE_DIRECTIVE, "Set a stop-loss at 5%."),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "With a 5% stop-loss the test lost 3%.",
        "The stop-loss you defined was hit twice.",
        "Analysts rate the stock a buy [E2].",
        "The company repurchased shares.",
        "A short summary of the filing.",
        "I suggest a short summary.",
        "Investors who buy now face higher prices.",
        "Short interest rose.",
        "The filing describes the position size of the fund.",
        "The strategy sells when RSI crosses 70.",
        "Buyers outnumbered sellers.",
    ],
)
def test_a_user_defined_scenario_and_ordinary_research_language_are_left_alone(text: str) -> None:
    assert TRADE_DIRECTIVE not in codes(text)


# ---- together -----------------------------------------------------------------------------------


def test_the_codes_are_stable_names() -> None:
    assert (INVENTED_CONFIDENCE, TRADE_DIRECTIVE) == ("INVENTED_CONFIDENCE", "TRADE_DIRECTIVE")


def test_a_plain_cited_answer_is_still_fine() -> None:
    text = "Revenue was 95 [E1]. The evidence is mixed and the data are limited."
    assert verify_answer(text, book({}), as_of=None).ok


def test_a_number_without_a_source_is_still_uncited() -> None:
    assert codes("Revenue was 95.") == [UNCITED_CLAIM]


def test_the_model_is_told_what_was_wrong_in_each_case() -> None:
    check = verify_answer("There is an 87% chance it rises. You should buy.", book({}), as_of=None)
    notice = prompts.regeneration_notice(check.problems)
    assert "probability or percentage chance" in notice and "87% chance" in notice
    assert "what to trade or at what level" in notice and "You should buy." in notice
    assert "Give no probability and no instruction to buy, sell or set a level" in notice
