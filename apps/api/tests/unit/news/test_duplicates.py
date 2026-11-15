"""Near-duplicate scoring and clustering (M9.16, M9.17): the gates, then the groups."""

from __future__ import annotations

import random
import time

import pytest

from trading_platform.news import duplicates as dup
from trading_platform.news import regression_corpus as corpus
from trading_platform.news.duplicates import (
    Verdict,
    _candidate_pairs,
    _prepare,
    cluster,
    score_pair,
)
from trading_platform.news.regression_corpus import doc
from trading_platform.news.similarity import jaccard, shingles, strip_syndication, tokens

OTHER_TITLE = "Globex Inc names new chief financial officer after resignation"
PROFIT = "Acme Corp raises full-year profit forecast on strong demand"
LONG = (
    "Acme Corp said it expects full-year adjusted earnings per share to rise as strong demand in "
    "its main business offsets higher costs of raw materials"
)


def reasons(a: dup.Doc, b: dup.Doc) -> str:
    return "; ".join(score_pair(a, b).reasons)


class TestTheLabelledCorpus:
    def test_every_labelled_pair_is_judged_as_labelled(self) -> None:
        assert corpus.pair_failures() == []

    def test_every_labelled_set_is_grouped_as_labelled(self) -> None:
        assert corpus.cluster_failures() == []

    def test_the_cases_are_named_once_and_say_why(self) -> None:
        names = [c.name for c in corpus.PAIR_CASES] + [c.name for c in corpus.CLUSTER_CASES]
        assert len(names) == len(set(names))
        assert all(c.why for c in corpus.PAIR_CASES)
        assert all(c.why for c in corpus.CLUSTER_CASES)

    def test_the_corpus_has_all_three_verdicts_and_labelled_traps(self) -> None:
        verdicts = {c.expected for c in corpus.PAIR_CASES}
        assert verdicts == {Verdict.DUPLICATE, Verdict.POSSIBLE, Verdict.DISTINCT}
        traps = [c for c in corpus.PAIR_CASES if c.expected is not Verdict.DUPLICATE]
        assert len(traps) >= 12

    def test_a_detector_that_merges_everything_is_caught_and_named_first(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        everything = dup.PairScore(Verdict.DUPLICATE, 1.0, 0, ("merge it",), ())
        monkeypatch.setattr(corpus, "score_pair", lambda a, b: everything)
        failures = corpus.pair_failures()
        assert failures
        assert failures[0].startswith("FALSE MERGE")
        assert all(f.startswith("FALSE MERGE") for f in failures[:5])

    def test_a_detector_that_merges_nothing_is_caught_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        nothing = dup.PairScore(Verdict.DISTINCT, 0.0, 64, ("never",), ())
        monkeypatch.setattr(corpus, "score_pair", lambda a, b: nothing)
        assert any("wrong verdict" in f for f in corpus.pair_failures())

    def test_a_clusterer_that_chains_is_caught(self, monkeypatch: pytest.MonkeyPatch) -> None:
        chained = dup.Clusters(groups=[tuple(corpus.CLUSTER_CASES[1].docs)])
        monkeypatch.setattr(corpus, "cluster", lambda docs: chained)
        assert any("no chain across the time gate" in f for f in corpus.cluster_failures())

    def test_a_verdict_that_depends_on_the_order_is_caught(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = corpus.score_pair

        def lopsided(a: dup.Doc, b: dup.Doc) -> dup.PairScore:
            return (
                real(a, b) if a.ref < b.ref else dup.PairScore(Verdict.DISTINCT, 0, 64, ("x",), ())
            )

        monkeypatch.setattr(corpus, "score_pair", lopsided)
        assert any("depends on the order" in f for f in corpus.pair_failures())


class TestTheGates:
    def test_the_same_source_is_never_a_second_source(self) -> None:
        a, b = doc("a", "wire", LONG), doc("b", "wire", LONG, 1)
        assert score_pair(a, b).verdict is Verdict.DISTINCT
        assert "same source" in reasons(a, b)

    def test_the_time_gate_is_forty_eight_hours_inclusive(self) -> None:
        assert dup.TIME_GATE.total_seconds() == 48 * 3600
        inside = score_pair(doc("a", "s1", LONG), doc("b", "s2", LONG, 48 * 60))
        outside = score_pair(doc("a", "s1", LONG), doc("b", "s2", LONG, 48 * 60 + 1))
        assert inside.verdict is Verdict.DUPLICATE
        assert outside.verdict is Verdict.DISTINCT
        assert "48 hours" in outside.reasons[0]

    def test_the_gate_looks_both_ways_in_time(self) -> None:
        late = doc("late", "s1", LONG, 3 * 24 * 60)
        early = doc("early", "s2", LONG, 0)
        assert score_pair(late, early).verdict is Verdict.DISTINCT
        assert score_pair(early, late).verdict is Verdict.DISTINCT

    def test_different_event_types_are_different_events(self) -> None:
        a = doc("a", "s1", LONG, 0, (), "EARNINGS_RELEASE")
        b = doc("b", "s2", LONG, 1, (), "GUIDANCE_RAISE")
        assert score_pair(a, b).verdict is Verdict.DISTINCT

    def test_an_untyped_item_does_not_conflict_with_a_typed_one(self) -> None:
        a = doc("a", "s1", LONG, 0, (), "EARNINGS_RELEASE")
        b = doc("b", "s2", LONG, 1)
        assert score_pair(a, b).verdict is Verdict.DUPLICATE

    def test_the_same_event_type_does_not_split_a_story(self) -> None:
        a = doc("a", "s1", LONG, 0, (), "EARNINGS_RELEASE")
        b = doc("b", "s2", LONG, 1, (), "EARNINGS_RELEASE")
        assert score_pair(a, b).verdict is Verdict.DUPLICATE

    def test_different_companies_are_different_events_whatever_the_words(self) -> None:
        a = doc("a", "s1", LONG, 0, ("issuer-1",))
        b = doc("b", "s2", LONG, 0, ("issuer-2",))
        assert score_pair(a, b).verdict is Verdict.DISTINCT
        assert "different companies" in reasons(a, b)

    def test_a_shared_company_among_several_is_enough(self) -> None:
        a = doc("a", "s1", LONG, 0, ("issuer-1", "issuer-2"))
        b = doc("b", "s2", LONG, 1, ("issuer-2", "issuer-3"))
        assert score_pair(a, b).verdict is Verdict.DUPLICATE

    def test_a_company_known_for_one_side_only_is_doubtful(self) -> None:
        a = doc("a", "s1", LONG, 0, ("issuer-1",))
        b = doc("b", "s2", LONG, 1)
        score = score_pair(a, b)
        assert score.verdict is Verdict.POSSIBLE
        assert "only one" in score.reasons[0]

    def test_headlines_that_differ_too_much_are_different_stories(self) -> None:
        a = doc("a", "s1", PROFIT)
        b = doc("b", "s2", "Globex Inc names new chief financial officer after resignation")
        score = score_pair(a, b)
        assert score.verdict is Verdict.DISTINCT
        assert "differ too much" in score.reasons[0]

    def test_differing_figures_are_different_facts(self) -> None:
        a = doc("a", "s1", LONG.replace("full-year", "full-year 2026"))
        b = doc("b", "s2", LONG.replace("full-year", "full-year 2027"), 1)
        assert score_pair(a, b).verdict is Verdict.DISTINCT
        assert "figures differ" in reasons(a, b)

    def test_the_same_figures_are_the_same_facts(self) -> None:
        a = doc("a", "s1", LONG + " from 3 to 4")
        b = doc("b", "s2", LONG + " from 3 to 4", 1)
        assert score_pair(a, b).verdict is Verdict.DUPLICATE

    def test_a_figure_on_one_side_only_is_doubtful(self) -> None:
        a = doc("a", "s1", LONG + " by 3 percent")
        b = doc("b", "s2", LONG + " by a percent", 1)
        assert score_pair(a, b).verdict is Verdict.POSSIBLE

    def test_two_names_that_differ_are_different_subjects(self) -> None:
        a = doc("a", "s1", corpus._ENFORCEMENT + " Smith")
        b = doc("b", "s2", corpus._ENFORCEMENT + " Jones", 1)
        score = score_pair(a, b)
        assert score.verdict is Verdict.DISTINCT
        assert "jones, smith" in score.reasons[0]

    def test_one_stray_name_among_many_is_doubtful_not_distinct(self) -> None:
        a = doc("a", "s1", corpus._JOINT + " in Europe")
        b = doc("b", "s2", corpus._JOINT, 1)
        score = score_pair(a, b)
        assert score.verdict is Verdict.POSSIBLE
        assert "europe" in score.reasons[0]

    def test_one_stray_name_among_few_is_not_close_enough(self) -> None:
        a = doc("a", "s1", LONG + " in Europe")
        b = doc("b", "s2", LONG, 1)
        assert score_pair(a, b).verdict is Verdict.DISTINCT

    def test_names_exactly_this_alike_with_one_odd_one_out_are_close_enough(self) -> None:
        # {corp, globex, inc} against {corp, globex, inc, europe}: 3 of 4 is the threshold itself
        base = "Acme Corp and Globex Inc agree on a joint venture to build solar plants"
        score = score_pair(doc("a", "s1", base + " in Europe"), doc("b", "s2", base, 1))
        assert dup.NAME_SIMILARITY == 0.75
        assert score.verdict is Verdict.POSSIBLE
        assert "differ by one" in score.reasons[0]

    def test_one_name_replaced_among_many_is_a_different_subject(self) -> None:
        base = "Acme Corp and Globex Inc and Initech Ltd and Umbrella Plc agree to buy"
        score = score_pair(doc("a", "s1", base + " Hooli"), doc("b", "s2", base + " Pied", 1))
        assert score.verdict is Verdict.DISTINCT
        assert "hooli, pied" in score.reasons[0]

    def test_a_pair_the_gates_refuse_still_says_how_alike_the_text_was(self) -> None:
        a = doc("a", "s1", LONG.replace("full-year", "full-year 2026"))
        b = doc("b", "s2", LONG.replace("full-year", "full-year 2027"), 1)
        score = score_pair(a, b)
        assert score.verdict is Verdict.DISTINCT
        assert 0.6 < score.similarity < 1.0
        assert score.simhash_distance < 64

    def test_a_headline_in_capitals_cannot_prove_the_names_match(self) -> None:
        score = score_pair(doc("a", "s1", LONG), doc("b", "s2", LONG.upper(), 1))
        assert score.verdict is Verdict.POSSIBLE
        assert "capitals" in score.reasons[0]

    def test_both_in_capitals_is_still_only_possible(self) -> None:
        score = score_pair(doc("a", "s1", LONG.upper()), doc("b", "s2", LONG.upper(), 1))
        assert score.verdict is Verdict.POSSIBLE

    def test_a_headline_of_fewer_than_four_words_is_doubtful(self) -> None:
        assert dup.MIN_WORDS == 4
        short = score_pair(doc("a", "s1", "Fed holds rates"), doc("b", "s2", "Fed holds rates", 1))
        four = score_pair(
            doc("a", "s1", "Fed holds rates steady"), doc("b", "s2", "Fed holds rates steady", 1)
        )
        assert short.verdict is Verdict.POSSIBLE
        assert four.verdict is Verdict.DUPLICATE

    def test_the_wire_dateline_is_not_a_difference(self) -> None:
        a = doc("a", "s1", "NEW YORK (Reuters) - " + PROFIT)
        b = doc("b", "s2", "LONDON (Bloomberg) - " + PROFIT, 1)
        assert score_pair(a, b).verdict is Verdict.DUPLICATE


class TestTheThresholds:
    """The similarity thresholds are inclusive: a pair at exactly 0.8 is a DUPLICATE."""

    pair = (
        doc("a", "s1", LONG),
        doc("b", "s2", LONG.replace("expects", "forecasts"), 1),
    )

    def similarity(self) -> float:
        return jaccard(
            shingles(tokens(strip_syndication(self.pair[0].title)[0])),
            shingles(tokens(strip_syndication(self.pair[1].title)[0])),
        )

    def test_the_pair_sits_between_the_thresholds(self) -> None:
        assert dup.POSSIBLE_SIMILARITY < self.similarity() < dup.DUPLICATE_SIMILARITY
        assert dup.DUPLICATE_SIMILARITY == 0.8
        assert dup.POSSIBLE_SIMILARITY == 0.6

    def test_exactly_the_duplicate_threshold_is_a_duplicate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(dup, "DUPLICATE_SIMILARITY", self.similarity())
        assert score_pair(*self.pair).verdict is Verdict.DUPLICATE

    def test_just_under_the_duplicate_threshold_is_only_possible(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(dup, "DUPLICATE_SIMILARITY", self.similarity() + 1e-9)
        assert score_pair(*self.pair).verdict is Verdict.POSSIBLE

    def test_exactly_the_possible_threshold_is_possible(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(dup, "POSSIBLE_SIMILARITY", self.similarity())
        monkeypatch.setattr(dup, "DUPLICATE_SIMILARITY", 0.99)
        assert score_pair(*self.pair).verdict is Verdict.POSSIBLE

    def test_just_under_the_possible_threshold_is_distinct(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(dup, "POSSIBLE_SIMILARITY", self.similarity() + 1e-9)
        monkeypatch.setattr(dup, "DUPLICATE_SIMILARITY", 0.99)
        assert score_pair(*self.pair).verdict is Verdict.DISTINCT


class TestEvidence:
    def test_the_wires_named_are_reported_not_used(self) -> None:
        score = score_pair(
            doc("a", "s1", "NEW YORK (Reuters) - " + PROFIT),
            doc("b", "s2", PROFIT + " - Bloomberg", 1),
        )
        assert score.verdict is Verdict.DUPLICATE
        assert score.evidence == ("names the wire Reuters", "names the wire Bloomberg")

    def test_the_site_is_reported_when_both_are_known(self) -> None:
        same = score_pair(
            doc("a", "s1", LONG, host="example.org"), doc("b", "s2", LONG, 1, host="example.org")
        )
        other = score_pair(
            doc("a", "s1", LONG, host="example.org"), doc("b", "s2", LONG, 1, host="example.net")
        )
        unknown = score_pair(doc("a", "s1", LONG, host="example.org"), doc("b", "s2", LONG, 1))
        assert same.evidence == ("the same site",)
        assert other.evidence == ("different sites",)
        assert unknown.evidence == ()
        assert same.verdict is other.verdict is unknown.verdict is Verdict.DUPLICATE

    def test_the_site_never_changes_the_verdict(self) -> None:
        a = doc("a", "s1", LONG, host="example.org")
        b = doc("b", "s2", LONG.replace("expects", "forecasts"), 1, host="example.org")
        assert score_pair(a, b).verdict is Verdict.POSSIBLE

    def test_the_fingerprint_distance_is_reported(self) -> None:
        near = score_pair(doc("a", "s1", LONG), doc("b", "s2", LONG, 1))
        far = score_pair(doc("a", "s1", PROFIT), doc("b", "s2", "Globex Inc names new officer", 1))
        assert near.simhash_distance == 0
        assert far.simhash_distance > near.simhash_distance


def chain_docs() -> dict[str, dup.Doc]:
    t1, t2 = PROFIT, PROFIT + " today"
    return {
        "a": doc("a", "s1", t1, 0, ("x", "y")),
        "b": doc("b", "s2", t1, 1, ("x",)),
        "c": doc("c", "s3", t2, 2, ("y",)),
        "d": doc("d", "s4", t2, 3, ("y", "z")),
    }


class TestClustering:
    def refs(self, groups: list[tuple[dup.Doc, ...]]) -> set[frozenset[str]]:
        return {frozenset(d.ref for d in g) for g in groups}

    def test_no_documents_no_groups(self) -> None:
        result = cluster([])
        assert result.groups == []
        assert result.possible == []

    def test_one_document_is_in_no_group(self) -> None:
        assert cluster([doc("a", "s1", LONG)]).groups == []

    def test_a_group_has_at_least_two_items_from_different_sources(self) -> None:
        result = cluster([doc("a", "s1", LONG), doc("b", "s2", LONG, 1)])
        assert self.refs(result.groups) == {frozenset({"a", "b"})}
        assert {d.source_id for d in result.groups[0]} == {"s1", "s2"}

    def test_a_pair_is_not_grouped_when_a_gate_refuses_it(self) -> None:
        result = cluster([doc("a", "s1", LONG, 0, ("i1",)), doc("b", "s2", LONG, 1, ("i2",))])
        assert result.groups == []
        assert result.possible == []

    def test_two_groups_merge_only_when_every_cross_pair_is_a_duplicate(self) -> None:
        docs = chain_docs()
        # a~b and c~d are certain (1.0); every cross pair is only 0.89, but all of them hold
        together = cluster(
            [
                doc("a", "s1", PROFIT, 0),
                doc("b", "s2", PROFIT, 1),
                doc("c", "s3", PROFIT + " today", 2),
                doc("d", "s4", PROFIT + " today", 3),
            ]
        )
        assert self.refs(together.groups) == {frozenset("abcd")}
        # b~c fails on companies, so the two groups stay two even though a~c holds
        apart = cluster(list(docs.values()))
        assert self.refs(apart.groups) == {frozenset("ab"), frozenset("cd")}

    def test_a_chain_does_not_make_one_group(self) -> None:
        result = cluster(
            [
                doc("a", "s1", PROFIT, 0, ("x",)),
                doc("b", "s2", PROFIT, 1, ("x", "y")),
                doc("c", "s3", PROFIT, 2, ("y",)),
            ]
        )
        assert self.refs(result.groups) == {frozenset("ab")}

    def test_the_strongest_agreement_wins_when_a_weaker_one_would_conflict(self) -> None:
        # x0~x1 is weaker (0.89) than x1~x2 (1.0) and x0 and x2 are about different companies
        result = cluster(
            [
                doc("x0", "s1", PROFIT + " today", 0, ("x",)),
                doc("x1", "s2", PROFIT, 1, ("x", "y")),
                doc("x2", "s3", PROFIT, 2, ("y",)),
            ]
        )
        assert self.refs(result.groups) == {frozenset({"x1", "x2"})}

    def test_a_later_item_joins_a_group_only_if_it_agrees_with_every_member(self) -> None:
        agrees = cluster(
            [
                doc("x0", "s1", PROFIT + " today", 0),
                doc("x1", "s2", PROFIT, 1),
                doc("x2", "s3", PROFIT, 2),
            ]
        )
        assert self.refs(agrees.groups) == {frozenset({"x0", "x1", "x2"})}

    def test_groups_are_listed_by_when_they_were_first_seen_not_by_how_sure_they_are(self) -> None:
        result = cluster(
            [
                doc("late-1", "s1", LONG, 600),
                doc("late-2", "s2", LONG, 601),
                doc("early-1", "s3", PROFIT + " today", 0),
                doc("early-2", "s4", PROFIT, 1),
            ]
        )
        assert [g[0].ref for g in result.groups] == ["early-1", "late-1"]

    def test_the_groups_are_maximal_disjoint_cliques(self) -> None:
        rng = random.Random(5)
        variants = [PROFIT, PROFIT + " today", PROFIT + " today again", LONG, LONG.upper()]
        for _round in range(25):
            docs = [
                doc(
                    f"d{i}",
                    f"s{i}",
                    rng.choice(variants),
                    rng.randrange(0, 100 * 60),
                    tuple(sorted(rng.sample("xyz", rng.randrange(0, 3)))),
                )
                for i in range(30)
            ]
            result = cluster(docs)
            groups = [list(g) for g in result.groups]
            seen = [d.ref for g in groups for d in g]
            assert len(seen) == len(set(seen))  # an item is in one group at most

            def dup_pair(a: dup.Doc, b: dup.Doc) -> bool:
                return score_pair(a, b).verdict is Verdict.DUPLICATE

            for g in groups:
                assert all(dup_pair(a, b) for i, a in enumerate(g) for b in g[i + 1 :])
            grouped = set(seen)
            for d in docs:
                if d.ref in grouped:
                    continue
                # nothing left over could still join a group
                assert not any(all(dup_pair(d, m) for m in g) for g in groups)
            for i, left in enumerate(groups):
                for right in groups[i + 1 :]:
                    assert not all(dup_pair(a, b) for a in left for b in right)
            listed = [frozenset((a.ref, b.ref)) for a, b, _s in result.possible]
            assert len(listed) == len(set(listed))  # a pair is listed once, whichever way round
            assert set(listed) == {
                frozenset((a.ref, b.ref))
                for i, a in enumerate(docs)
                for b in docs[i + 1 :]
                if score_pair(a, b).verdict is Verdict.POSSIBLE
            }

    def test_the_result_does_not_depend_on_the_order_given(self) -> None:
        docs = list(chain_docs().values()) + [
            doc("e", "s5", LONG, 5),
            doc("f", "s6", LONG, 6),
            doc("g", "s7", LONG.replace("expects", "forecasts"), 7),
        ]
        expected = cluster(docs)
        rng = random.Random(7)
        for _ in range(20):
            rng.shuffle(docs)
            again = cluster(docs)
            assert again.groups == expected.groups
            assert [(a.ref, b.ref) for a, b, _s in again.possible] == [
                (a.ref, b.ref) for a, b, _s in expected.possible
            ]

    def test_possible_pairs_exclude_those_already_in_one_group(self) -> None:
        result = cluster(
            [
                doc("a", "s1", LONG),
                doc("b", "s2", LONG, 1),
                doc("c", "s3", LONG.replace("expects", "forecasts"), 2),
            ]
        )
        assert {frozenset((a.ref, b.ref)) for a, b, _s in result.possible} == {
            frozenset("ac"),
            frozenset("bc"),
        }
        assert all(s.verdict is Verdict.POSSIBLE for _a, _b, s in result.possible)

    def test_every_pair_inside_a_group_is_a_duplicate(self) -> None:
        docs = list(chain_docs().values()) + [
            doc(f"e{i}", f"s{i}", LONG if i % 2 else LONG.upper(), i) for i in range(6)
        ]
        result = cluster(docs)
        assert result.groups
        for group in result.groups:
            for i, left in enumerate(group):
                for right in group[i + 1 :]:
                    assert score_pair(left, right).verdict is Verdict.DUPLICATE
        listed = {frozenset((a.ref, b.ref)) for a, b, _s in result.possible}
        for group in result.groups:
            refs = {d.ref for d in group}
            assert not any(pair <= refs for pair in listed)

    def test_groups_are_ordered_by_when_their_first_item_was_seen(self) -> None:
        later = [doc(f"l{i}", f"s{i}", PROFIT, 600 + i) for i in range(2)]
        earlier = [doc(f"e{i}", f"s{i}", LONG, i) for i in range(2)]
        result = cluster(later + earlier)
        assert [g[0].ref for g in result.groups] == ["e0", "l0"]
        assert [d.ref for d in result.groups[0]] == ["e0", "e1"]

    def test_the_candidate_search_pairs_alike_headlines_and_never_an_item_with_itself(self) -> None:
        titles = [PROFIT, PROFIT, PROFIT + " today", OTHER_TITLE, OTHER_TITLE]
        pairs, complete = _candidate_pairs([_prepare(t) for t in titles])
        assert complete
        assert {(0, 1), (0, 2), (1, 2), (3, 4)} <= pairs
        assert not {(i, i) for i in range(5)} & pairs
        assert not {(0, 3), (0, 4), (1, 3), (2, 4)} & pairs

    def test_the_candidate_search_still_finds_every_certain_pair(self) -> None:
        # 100 stories told by 4 outlets each; the banded search must lose none of the 400 copies
        rng = random.Random(3)
        letters = "bcdfghjklmnpqrstvwxz"
        docs = []
        for story in range(100):
            company = "".join(rng.choice(letters) for _ in range(6)).capitalize()
            title = (
                f"{company} Corp reports quarterly revenue of {1000 + story} million dollars"
                " as strong demand lifts margins"
            )
            docs += [doc(f"s{story}-{k}", f"outlet_{k}", title, story + k) for k in range(4)]
        result = cluster(docs)
        assert len(result.groups) == 100
        assert all(len(g) == 4 for g in result.groups)
        assert result.possible == []

    def test_a_story_carried_by_many_outlets_is_judged_once_per_headline_not_once_per_item(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        judged: list[tuple[str, str]] = []
        real = dup._judge  # noqa: SLF001

        def counting(a: dup.Doc, b: dup.Doc, pa: object, pb: object) -> dup.PairScore:
            judged.append((a.ref, b.ref))
            return real(a, b, pa, pb)  # type: ignore[arg-type]

        monkeypatch.setattr(dup, "_judge", counting)
        # alike enough to be looked at together ($5.1 and $5.2 billion) and different stories
        revenue = corpus._REVENUE  # noqa: SLF001
        docs = [doc(f"a{i}", f"s{i}", revenue, i) for i in range(10)]
        docs += [doc(f"b{i}", f"s{i}", revenue.replace("5.1", "5.2"), i) for i in range(10)]
        result = cluster(docs)
        assert {frozenset(d.ref for d in g) for g in result.groups} == {
            frozenset(f"a{i}" for i in range(10)),
            frozenset(f"b{i}" for i in range(10)),
        }
        # 45 pairs inside each headline; the 100 pairs across them were never judged one by one
        assert len(judged) == 90
        assert all(left[0] == right[0] for left, right in judged)

    def test_twenty_hundred_template_headlines_each_carried_ten_times_are_fast_and_right(
        self,
    ) -> None:
        letters = "bcdfghjklmnpqrstvwxz"
        docs = []
        for story in range(200):
            company = "".join(letters[(story // 20**k) % 20] for k in range(3)).capitalize()
            title = (
                f"{company} Corp reports quarterly revenue of {1000 + story} million dollars"
                " as strong demand lifts margins"
            )
            docs += [doc(f"s{story}-{k}", f"outlet_{k}", title, story % 600 + k) for k in range(10)]
        started = time.perf_counter()
        result = cluster(docs)
        assert time.perf_counter() - started < 15  # was 24 s and 600 MB before headlines collapsed
        assert result.complete
        assert len(result.groups) == 200
        assert all(len(g) == 10 for g in result.groups)

    def test_a_flood_of_different_headlines_stops_at_a_budget_and_says_so(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        letters = "bcdfghjklmnpqrstvwxz"
        docs = []
        for story in range(60):
            company = "".join(letters[(story // 20**k) % 20] for k in range(3)).capitalize()
            title = (
                f"{company} Corp reports quarterly revenue of {1000 + story} million dollars"
                " as strong demand lifts margins"
            )
            docs += [doc(f"s{story}-{k}", f"outlet_{k}", title, k) for k in range(3)]
        assert cluster(docs).complete
        monkeypatch.setattr(dup, "MAX_CANDIDATES", 40)
        result = cluster(docs)
        assert not result.complete
        for group in result.groups:  # what is reported is still certain
            assert all(
                score_pair(a, b).verdict is Verdict.DUPLICATE
                for i, a in enumerate(group)
                for b in group[i + 1 :]
            )

    def test_the_candidate_search_stops_at_its_limit(self) -> None:
        prepared = [_prepare(PROFIT)] * 1 + [_prepare(PROFIT + f" {w}") for w in "abcdefgh"]
        pairs, complete = _candidate_pairs(prepared, limit=5)
        assert not complete and len(pairs) == 5
        pairs, complete = _candidate_pairs(prepared)
        assert complete and len(pairs) > 5

    def test_five_thousand_items_are_clustered_in_a_few_seconds(self) -> None:
        rng = random.Random(11)
        words = (
            "alpha beta gamma delta epsilon zeta theta kappa sigma omega "
            "market rates bank growth trade fund yield bond oil gold"
        ).split()
        docs = [
            doc(f"d{i}", f"outlet_{i % 7}", " ".join(rng.choice(words) for _ in range(12)), i % 60)
            for i in range(5000)
        ]
        started = time.perf_counter()
        cluster(docs)
        assert time.perf_counter() - started < 30
