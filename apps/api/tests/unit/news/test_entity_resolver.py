"""The M9.19 resolver as a pure function: what it links, and above all what it refuses to."""

from __future__ import annotations

import uuid
from datetime import date

from trading_platform.news.entity_resolver import (
    AliasEntry,
    Reason,
    SymbolEntry,
    looks_like_a_ticker,
    normalize,
    resolve,
)

DAY = date(2026, 6, 10)

ACME_ISSUER = uuid.UUID(int=1)
ACME_STOCK = uuid.UUID(int=2)
CAT_ISSUER = uuid.UUID(int=3)
CAT_STOCK = uuid.UUID(int=4)
TARGET_ISSUER = uuid.UUID(int=5)
TARGET_STOCK = uuid.UUID(int=6)
OTHER_ISSUER = uuid.UUID(int=7)
OTHER_STOCK = uuid.UUID(int=8)


def alias(
    n: int,
    entity: uuid.UUID,
    text: str,
    *,
    entity_type: str = "ISSUER",
    ambiguous: bool = False,
    start: date = date(2020, 1, 1),
    end: date | None = None,
) -> AliasEntry:
    return AliasEntry(
        alias_id=uuid.UUID(int=1000 + n),
        entity_type=entity_type,
        entity_id=entity,
        alias=text,
        normalized=normalize(text),
        ambiguous=ambiguous,
        valid_from=start,
        valid_to=end,
    )


def symbol(
    instrument: uuid.UUID,
    text: str,
    *labels: str,
    issuer: uuid.UUID | None = None,
    start: date | None = None,
    end: date | None = None,
) -> SymbolEntry:
    return SymbolEntry(
        instrument_id=instrument,
        symbol=text,
        venue_labels=frozenset(normalize(label) for label in labels),
        valid_from=start,
        valid_to=end,
        issuers=((issuer, None, None),) if issuer else (),
    )


ALIASES = [
    alias(1, ACME_ISSUER, "Acme Robotics Inc."),
    alias(2, ACME_ISSUER, "Acme"),
    alias(3, TARGET_ISSUER, "Target", ambiguous=True),
    alias(4, TARGET_ISSUER, "Target Corporation"),
]
SYMBOLS = [
    symbol(ACME_STOCK, "ACME", "NASDAQ", "XNAS", "Nasdaq Global Select Market", issuer=ACME_ISSUER),
    symbol(CAT_STOCK, "CAT", "NYSE", "XNYS", issuer=CAT_ISSUER),
    symbol(TARGET_STOCK, "TGT", "NYSE", "XNYS", issuer=TARGET_ISSUER),
]


def linked(text: str, *, on: date = DAY, aliases=None, symbols=None):  # type: ignore[no-untyped-def]
    result = resolve(
        text, ALIASES if aliases is None else aliases, SYMBOLS if symbols is None else symbols, on
    )
    return {(c.entity_type, c.entity_id): (c.method, c.matched_value) for c in result.candidates}


def test_normalize_keeps_letters_and_digits_one_space_between_words() -> None:
    assert normalize("  AT&T's  Q3—Results ") == "at t s q3 results"
    assert normalize("Société Générale") == normalize("SOCIÉTÉ GÉNÉRALE")
    assert normalize("ＡＢＣ") == "abc"  # full-width letters fold to plain ones


def test_a_short_run_of_capitals_looks_like_a_ticker_and_a_name_does_not() -> None:
    assert looks_like_a_ticker("CAT")
    assert looks_like_a_ticker("BRK.B")
    assert not looks_like_a_ticker("Caterpillar")
    assert not looks_like_a_ticker("Acme Robotics")
    assert not looks_like_a_ticker("TOOLONGNAME")


# ---- names ---------------------------------------------------------------------------------


def test_a_registered_name_links_its_company_and_says_what_matched() -> None:
    found = linked("Acme Robotics Inc. raises its outlook")
    assert found == {("ISSUER", ACME_ISSUER): ("ALIAS_REGISTRY", "Acme Robotics Inc.")}


def test_a_name_of_more_than_one_word_is_matched_without_regard_to_case() -> None:
    assert linked("ACME ROBOTICS INC. RAISES OUTLOOK") == {
        ("ISSUER", ACME_ISSUER): ("ALIAS_REGISTRY", "Acme Robotics Inc.")
    }


def test_a_one_word_name_must_be_written_as_registered() -> None:
    assert ("ISSUER", ACME_ISSUER) in linked("Acme raises its outlook")
    assert linked("an acme of achievement") == {}
    assert linked("ACME RAISES OUTLOOK") == {}  # the capitals are not how the name was registered


def test_a_name_is_matched_on_whole_words_only() -> None:
    assert linked("Acmes and Acmeville") == {}
    assert linked("Acme's earnings") != {}
    assert linked("the (Acme) deal") != {}


def test_a_name_must_start_a_word_as_well_as_end_one() -> None:
    assert linked("MegaAcme rises") == {}
    assert linked("Acme-backed fund") != {}


def test_capital_words_that_are_nobodys_symbol_are_not_reported_at_all() -> None:
    result = resolve("FOMC holds rates as GDP and CPI beat", ALIASES, SYMBOLS, DAY)
    assert result.candidates == () and result.rejections == ()


def test_a_name_applies_only_on_the_days_it_was_valid_inclusive_of_both_ends() -> None:
    aliases = [
        alias(1, ACME_ISSUER, "Formerly Known Corp", start=date(2020, 1, 1), end=date(2024, 3, 31))
    ]
    text = "Formerly Known Corp reports"
    assert linked(text, on=date(2019, 12, 31), aliases=aliases) == {}
    assert linked(text, on=date(2020, 1, 1), aliases=aliases) != {}
    assert linked(text, on=date(2024, 3, 31), aliases=aliases) != {}
    assert linked(text, on=date(2024, 4, 1), aliases=aliases) == {}


def test_a_name_registered_to_two_entities_links_neither() -> None:
    aliases = [
        alias(1, ACME_ISSUER, "Shared Name Holdings"),
        alias(2, OTHER_ISSUER, "Shared Name Holdings"),
    ]
    result = resolve("Shared Name Holdings said", aliases, SYMBOLS, DAY)
    assert result.candidates == ()
    assert [r.reason for r in result.rejections] == [Reason.NAME_OF_SEVERAL]


def test_two_rows_for_the_same_entity_are_one_link() -> None:
    aliases = [
        alias(1, ACME_ISSUER, "Acme Robotics Inc."),
        alias(2, ACME_ISSUER, "Acme Robotics Inc.", start=date(2025, 1, 1)),
    ]
    result = resolve("Acme Robotics Inc. said", aliases, SYMBOLS, DAY)
    assert len(result.candidates) == 1


def test_a_name_that_is_also_an_ordinary_word_links_nothing_on_its_own() -> None:
    result = resolve("Analysts raise the price Target on the sector", ALIASES, SYMBOLS, DAY)
    assert result.candidates == ()
    assert [r.reason for r in result.rejections] == [Reason.AMBIGUOUS_NAME_ALONE]
    assert linked("Target announces a store opening") == {}


def test_an_ambiguous_name_links_when_the_companys_plain_name_is_also_there() -> None:
    found = linked("Target Corporation says Target will open 20 stores")
    assert found == {("ISSUER", TARGET_ISSUER): ("ALIAS_REGISTRY", "Target Corporation")}


def test_an_ambiguous_name_links_when_the_companys_symbol_with_its_market_backs_it() -> None:
    found = linked("Target (NYSE: TGT) raises its forecast")
    assert found[("ISSUER", TARGET_ISSUER)] == ("ALIAS_REGISTRY", "Target")
    assert found[("INSTRUMENT", TARGET_STOCK)] == ("CONTEXT_QUALIFIED_SYMBOL", "NYSE: TGT")


def test_another_companys_symbol_does_not_back_an_ambiguous_name_up() -> None:
    found = linked("Target hires; shares of Caterpillar (NYSE: CAT) rose")
    assert ("ISSUER", TARGET_ISSUER) not in found
    assert ("INSTRUMENT", CAT_STOCK) in found


def test_one_row_saying_a_name_is_ambiguous_makes_the_name_need_backing() -> None:
    aliases = [
        alias(1, ACME_ISSUER, "Acme Group"),
        alias(2, ACME_ISSUER, "Acme Group", ambiguous=True, start=date(2025, 1, 1)),
    ]
    result = resolve("Acme Group says", aliases, SYMBOLS, DAY)
    assert result.candidates == ()
    assert [r.reason for r in result.rejections] == [Reason.AMBIGUOUS_NAME_ALONE]


def test_a_symbol_backs_up_a_name_only_while_its_instrument_belonged_to_that_company() -> None:
    ended = SymbolEntry(
        TARGET_STOCK,
        "TGT",
        frozenset({"nyse"}),
        None,
        None,
        ((TARGET_ISSUER, date(2000, 1, 1), date(2025, 12, 31)),),
    )
    text = "Target (NYSE: TGT) raises its forecast"
    inside = resolve(text, ALIASES, [ended], date(2025, 12, 31))
    after = resolve(text, ALIASES, [ended], date(2026, 1, 1))
    assert ("ISSUER", TARGET_ISSUER) in {(c.entity_type, c.entity_id) for c in inside.candidates}
    assert ("ISSUER", TARGET_ISSUER) not in {(c.entity_type, c.entity_id) for c in after.candidates}
    assert [c.entity_id for c in after.candidates] == [TARGET_STOCK]  # the symbol still stands


# ---- symbols -------------------------------------------------------------------------------


def test_a_symbol_with_its_market_named_links_the_instrument() -> None:
    for text in (
        "Acme (NASDAQ: ACME) rallies",
        "Acme (Nasdaq:ACME) rallies",
        "Acme (nasdaq : ACME) rallies",
        "Acme (XNAS: ACME) rallies",
        "Acme (Nasdaq Global Select Market: ACME) rallies",
    ):
        found = linked(text, aliases=[])
        assert list(found) == [("INSTRUMENT", ACME_STOCK)], text
        assert found[("INSTRUMENT", ACME_STOCK)][0] == "CONTEXT_QUALIFIED_SYMBOL"


def test_the_symbol_is_as_written_and_a_trailing_full_stop_is_not_part_of_it() -> None:
    found = linked("Shares of Acme rose (NASDAQ: ACME). More later", aliases=[])
    assert found == {("INSTRUMENT", ACME_STOCK): ("CONTEXT_QUALIFIED_SYMBOL", "NASDAQ: ACME")}
    assert linked("Acme was up on NASDAQ: ACME.", aliases=[]) != {}


def test_a_symbol_on_the_wrong_market_links_nothing() -> None:
    assert linked("Acme (NYSE: ACME) rallies", aliases=[]) == {}
    assert linked("Acme (LSE: ACME) rallies", aliases=[]) == {}


def test_a_bare_ticker_is_never_a_company() -> None:
    for text in ("CAT rallies after earnings", "Buy $CAT now", "the CAT is out of the bag"):
        result = resolve(text, ALIASES, SYMBOLS, DAY)
        assert result.candidates == (), text
        assert [r.reason for r in result.rejections] == [Reason.BARE_SYMBOL], text


def test_a_bare_ticker_inside_a_qualified_symbol_is_not_also_a_rejection() -> None:
    result = resolve("Caterpillar (NYSE: CAT) rallies", ALIASES, SYMBOLS, DAY)
    assert [c.entity_id for c in result.candidates] == [CAT_STOCK]
    assert result.rejections == ()


def test_a_bare_ticker_is_reported_once_however_often_it_appears() -> None:
    result = resolve("CAT up, CAT down, CAT sideways", ALIASES, SYMBOLS, DAY)
    assert len(result.rejections) == 1


def test_a_symbol_outside_the_days_it_applied_does_not_match() -> None:
    symbols = [symbol(ACME_STOCK, "ACME", "NASDAQ", start=date(2022, 1, 1), end=date(2025, 12, 31))]
    text = "Acme (NASDAQ: ACME) rallies"
    assert linked(text, on=date(2021, 12, 31), aliases=[], symbols=symbols) == {}
    assert linked(text, on=date(2022, 1, 1), aliases=[], symbols=symbols) != {}
    assert linked(text, on=date(2025, 12, 31), aliases=[], symbols=symbols) != {}
    assert linked(text, on=date(2026, 1, 1), aliases=[], symbols=symbols) == {}


def test_a_symbol_on_a_market_that_belongs_to_two_instruments_that_day_links_neither() -> None:
    symbols = [
        symbol(ACME_STOCK, "ACME", "NASDAQ"),
        symbol(OTHER_STOCK, "ACME", "NASDAQ"),
    ]
    result = resolve("Acme (NASDAQ: ACME) rallies", [], symbols, DAY)
    assert result.candidates == ()
    assert [r.reason for r in result.rejections] == [Reason.SYMBOL_OF_SEVERAL]


def test_a_symbol_reused_by_a_successor_resolves_by_the_day() -> None:
    symbols = [
        symbol(ACME_STOCK, "OLD", "NASDAQ", end=date(2023, 12, 31)),
        symbol(OTHER_STOCK, "OLD", "NASDAQ", start=date(2024, 6, 1)),
    ]
    text = "Shares (NASDAQ: OLD) moved"
    assert list(linked(text, on=date(2023, 5, 1), aliases=[], symbols=symbols)) == [
        ("INSTRUMENT", ACME_STOCK)
    ]
    assert list(linked(text, on=date(2025, 5, 1), aliases=[], symbols=symbols)) == [
        ("INSTRUMENT", OTHER_STOCK)
    ]
    assert linked(text, on=date(2024, 2, 1), aliases=[], symbols=symbols) == {}


# ---- the ladder ----------------------------------------------------------------------------


def test_the_name_rung_is_kept_when_the_symbol_rung_finds_the_same_entity() -> None:
    aliases = [alias(1, ACME_STOCK, "Acme Robotics Inc.", entity_type="INSTRUMENT")]
    found = linked("Acme Robotics Inc. (NASDAQ: ACME) rallies", aliases=aliases)
    assert found == {("INSTRUMENT", ACME_STOCK): ("ALIAS_REGISTRY", "Acme Robotics Inc.")}


def test_a_company_and_its_stock_are_two_links_when_each_is_named() -> None:
    found = linked("Acme Robotics Inc. (NASDAQ: ACME) rallies")
    assert set(found) == {("ISSUER", ACME_ISSUER), ("INSTRUMENT", ACME_STOCK)}


def test_candidates_come_strongest_rung_first() -> None:
    text = "Caterpillar (NYSE: CAT) and Acme Robotics Inc. both said"
    result = resolve(text, ALIASES, SYMBOLS, DAY)
    assert [c.method for c in result.candidates] == ["ALIAS_REGISTRY", "CONTEXT_QUALIFIED_SYMBOL"]


def test_an_empty_text_and_an_empty_registry_resolve_to_nothing() -> None:
    assert resolve("", ALIASES, SYMBOLS, DAY).candidates == ()
    assert resolve("Acme Robotics Inc.", [], [], DAY).candidates == ()


def test_the_answer_does_not_depend_on_the_order_the_registry_is_listed_in() -> None:
    text = "Target (NYSE: TGT) and Acme Robotics Inc. (NASDAQ: ACME), Shared Name Holdings"
    forward = resolve(text, ALIASES, SYMBOLS, DAY)
    backward = resolve(text, list(reversed(ALIASES)), list(reversed(SYMBOLS)), DAY)
    assert forward == backward
