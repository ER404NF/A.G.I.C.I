"""Text similarity for near-duplicate detection (M9.16): the pure functions, one rule at a time."""

from __future__ import annotations

import pytest

from trading_platform.news.similarity import (
    BANDS,
    PERMUTATIONS,
    SHINGLE,
    WIRES,
    bands,
    figures,
    hamming,
    jaccard,
    minhash,
    minhash_estimate,
    names,
    normalize,
    shingles,
    shouting,
    simhash,
    strip_syndication,
    tokens,
)


class TestNormalizeAndTokens:
    def test_case_folds_and_normalizes_compatibility_forms(self) -> None:
        assert normalize("Ａcme Straße") == "acme strasse"

    def test_words_and_figures_in_order(self) -> None:
        assert tokens("Acme's profit rose 5.1% to $1,234.56") == [
            "acme's",
            "profit",
            "rose",
            "5.1%",
            "to",
            "1,234.56",
        ]

    def test_a_hyphen_separates_words_and_an_underscore_is_dropped(self) -> None:
        assert tokens("full-year_profit") == ["full", "year", "profit"]

    def test_a_figure_keeps_its_decimals_so_5_1_and_5_2_differ(self) -> None:
        assert figures(tokens("revenue $5.1 billion")) != figures(tokens("revenue $5.2 billion"))

    def test_figures_are_only_the_numbers(self) -> None:
        assert figures(tokens("Q3 revenue of 5.1 billion up 3%")) == {"3", "5.1", "3%"}

    def test_nothing_in_nothing_out(self) -> None:
        assert tokens("") == []
        assert figures([]) == frozenset()


class TestShinglesAndJaccard:
    def test_runs_of_the_shingle_size(self) -> None:
        assert SHINGLE == 3
        assert shingles(["a", "b", "c", "d"]) == {"a b c", "b c d"}

    def test_a_text_shorter_than_the_size_is_one_shingle_of_everything(self) -> None:
        assert shingles(["a", "b"]) == {"a b"}
        assert shingles(["a"]) == {"a"}

    def test_no_words_no_shingles(self) -> None:
        assert shingles([]) == frozenset()

    def test_jaccard_is_intersection_over_union(self) -> None:
        assert jaccard({"a", "b", "c"}, {"b", "c", "d"}) == pytest.approx(0.5)
        assert jaccard({"a"}, {"a"}) == 1.0
        assert jaccard({"a"}, {"b"}) == 0.0

    def test_two_empty_sets_share_nothing(self) -> None:
        assert jaccard(set(), set()) == 0.0

    def test_duplicates_in_the_input_do_not_count_twice(self) -> None:
        assert jaccard(["a", "a", "b"], ["a", "b"]) == 1.0


class TestNames:
    def test_the_first_word_of_a_headline_is_not_a_name(self) -> None:
        assert names("Acme Corp raises forecast") == {"corp"}

    def test_a_name_is_kept_when_it_is_not_first(self) -> None:
        assert names("Shares of Acme Corp rise") == {"acme", "corp"}

    def test_function_and_calendar_words_are_not_names(self) -> None:
        assert names("Profit rose in March after the Monday report") == frozenset()

    def test_case_is_the_signal(self) -> None:
        assert names("Shares of Target rise") == {"target"}
        assert names("Shares hit the target price") == frozenset()

    def test_initialisms_count(self) -> None:
        assert names("Profit at IBM and SAP rises") == {"ibm", "sap"}

    def test_a_headline_in_capitals_has_no_names_to_read(self) -> None:
        assert names("ACME CORP RAISES FORECAST ON STRONG DEMAND") == frozenset()

    def test_fullwidth_capitals_are_read_as_capitals(self) -> None:
        assert names("Shares of Ａcme Ｃorp rise") == {"acme", "corp"}

    def test_shouting_needs_most_letters_to_be_capitals(self) -> None:
        assert shouting("ACME CORP RAISES FORECAST")
        assert shouting("ACME CORP RAISES FORECAST ON demand")  # 73% capitals
        assert not shouting("ACME CORP RAISES forecast")  # 64% capitals
        assert shouting("Acme CORP RAISES FORECAST ON DEMAND")
        assert not shouting("Acme Corp raises forecast on DEMAND")
        assert not shouting("")
        assert not shouting("1234 5.1%")

    def test_fullwidth_capitals_count_as_shouting(self) -> None:
        assert shouting("ＡＣＭＥ CORP")


class TestStripSyndication:
    def test_a_dateline_is_dropped_and_the_wire_named(self) -> None:
        assert strip_syndication("NEW YORK (Reuters) - Acme raises forecast") == (
            "Acme raises forecast",
            ("Reuters",),
        )

    def test_a_dateline_with_a_colon_or_a_dash_variant(self) -> None:
        assert strip_syndication("LONDON (Bloomberg): Acme raises forecast")[0] == (
            "Acme raises forecast"
        )
        assert strip_syndication("LONDON (AFP) — Acme raises forecast")[0] == (
            "Acme raises forecast"
        )

    @pytest.mark.parametrize("separator", ["-", "–", "—", "|"])
    def test_a_known_publisher_at_the_end_is_dropped(self, separator: str) -> None:
        assert strip_syndication(f"Acme raises forecast {separator} Reuters") == (
            "Acme raises forecast",
            ("Reuters",),
        )

    def test_a_multi_word_publisher(self) -> None:
        assert strip_syndication("Acme raises forecast - The Wall Street Journal") == (
            "Acme raises forecast",
            ("The Wall Street Journal",),
        )

    def test_a_clause_after_a_dash_is_not_a_publisher(self) -> None:
        assert strip_syndication("Acme raises forecast - Shares Jump") == (
            "Acme raises forecast - Shares Jump",
            (),
        )

    def test_an_unknown_publisher_is_left_alone(self) -> None:
        assert strip_syndication("Acme raises forecast - Daily Gazette")[1] == ()

    def test_a_publisher_name_inside_the_headline_stays(self) -> None:
        assert strip_syndication("Reuters poll sees Acme raising forecast") == (
            "Reuters poll sees Acme raising forecast",
            (),
        )

    def test_a_dateline_and_a_suffix_together(self) -> None:
        text, wires = strip_syndication("PARIS (AFP) - Acme raises forecast - Bloomberg")
        assert text == "Acme raises forecast"
        assert wires == ("AFP", "Bloomberg")

    def test_text_with_neither_is_unchanged_apart_from_spaces(self) -> None:
        assert strip_syndication("  Acme raises forecast  ") == ("Acme raises forecast", ())

    @pytest.mark.parametrize("wire", WIRES)
    def test_every_publisher_on_the_list_can_be_stripped(self, wire: str) -> None:
        assert strip_syndication(f"Acme raises forecast - {wire}") == (
            "Acme raises forecast",
            (wire,),
        )

    def test_the_major_wires_are_on_the_list_once_each(self) -> None:
        assert {"Reuters", "Bloomberg", "AP", "AFP", "Associated Press"} <= set(WIRES)
        assert len(WIRES) == len(set(WIRES))

    def test_a_publisher_name_with_an_apostrophe(self) -> None:
        assert strip_syndication("Acme raises forecast - Barron's")[1] == ("Barron's",)

    def test_the_match_ignores_case(self) -> None:
        assert strip_syndication("Acme raises forecast - REUTERS")[1] == ("REUTERS",)
        assert (
            strip_syndication("Acme raises forecast - Wall street Journal")[1] == ()
        )  # not a title


class TestMinHashAndSimHash:
    def test_same_set_same_signature(self) -> None:
        a = shingles(tokens("acme raises full year profit forecast on strong demand"))
        assert minhash(a) == minhash(set(a))
        assert len(minhash(a)) == PERMUTATIONS

    def test_the_signature_is_the_same_on_every_run(self) -> None:
        # fixed seeds: a regression here would change every report between machines
        assert minhash({"a b c"})[:2] == minhash({"a b c"})[:2]
        assert minhash({"a b c"}) != minhash({"a b d"})

    def test_the_estimate_tracks_the_exact_similarity(self) -> None:
        left = {f"s{i}" for i in range(100)}
        right = {f"s{i}" for i in range(20, 120)}  # 80 shared of 120
        assert minhash_estimate(minhash(left), minhash(right)) == pytest.approx(
            jaccard(left, right), abs=0.2
        )
        assert minhash_estimate(minhash(left), minhash(left)) == 1.0

    def test_disjoint_sets_estimate_near_zero(self) -> None:
        left = {f"a{i}" for i in range(50)}
        right = {f"b{i}" for i in range(50)}
        assert minhash_estimate(minhash(left), minhash(right)) < 0.1

    def test_an_empty_set_has_a_signature_that_matches_no_real_text(self) -> None:
        assert minhash(set()) == tuple([0] * PERMUTATIONS)
        assert minhash_estimate(minhash(set()), minhash({"a b c"})) == 0.0

    def test_identical_signatures_share_every_band(self) -> None:
        sig = minhash({"a b c", "b c d"})
        assert bands(sig) == bands(sig)
        assert len(bands(sig)) == BANDS

    def test_a_band_key_names_its_position(self) -> None:
        sig = tuple(range(PERMUTATIONS))
        keys = bands(sig)
        assert [index for index, _rows in keys] == list(range(BANDS))
        assert keys[1][1] == tuple(range(4, 8))

    def test_simhash_is_close_for_close_texts_and_far_for_different_ones(self) -> None:
        a = tokens("acme corp raises full year profit forecast on strong demand in europe today")
        b = tokens("acme corp raises full year profit forecast on strong demand in europe")
        c = tokens("central bank holds interest rates steady amid inflation worries this week")
        assert hamming(simhash(a), simhash(a)) == 0
        assert hamming(simhash(a), simhash(b)) < hamming(simhash(a), simhash(c))

    def test_a_tied_vote_leaves_the_bit_clear(self) -> None:
        # two different words vote opposite ways on every bit where their hashes differ
        assert simhash(["x", "y"]) == simhash(["x"]) & simhash(["y"])
        assert simhash(["x"]) != simhash(["y"])

    def test_simhash_of_nothing_is_zero(self) -> None:
        assert simhash([]) == 0

    def test_the_fingerprints_are_the_same_on_every_machine_and_version(self) -> None:
        # golden values: a change to the hash, the weights or the tie rule changes every report
        words = tokens(
            "Acme Corp raises full-year profit forecast on strong demand as demand for Acme"
            " growth stays strong"
        )
        assert simhash(words) == 12214012942794308153
        assert minhash(shingles(words))[:4] == (
            2524317559157323176,
            4364999529587960443,
            1314734247964720394,
            1704029574828609814,
        )
        assert hamming(simhash(words), simhash(tokens("acme corp raises profit forecast"))) == 21

    def test_hamming_counts_differing_bits(self) -> None:
        assert hamming(0b1010, 0b0110) == 2
        assert hamming(5, 5) == 0
