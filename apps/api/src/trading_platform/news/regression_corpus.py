"""Labelled cases for near-duplicate detection and event clustering (M9.16, M9.17, M9.45).

Each case says what a person would conclude and why, and ``news doctor`` runs them against the
real code on every run. The costly mistake is a FALSE MERGE (two different stories called one), so
those cases are labelled and a miss in them is reported first; calling a duplicate "possible" is the
cheap mistake the design prefers.

Everything here is made up: no real publisher, company or headline.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from trading_platform.news.duplicates import Doc, Verdict, cluster, score_pair

T0 = datetime(2026, 1, 12, 12, 0, tzinfo=UTC)

_PROFIT = "Acme Corp raises full-year profit forecast on strong demand"
_LONG = (
    "Acme Corp said it expects full-year adjusted earnings per share to rise as strong demand in "
    "its main business offsets higher costs of raw materials"
)
_REVENUE = (
    "Acme Corp reports third-quarter revenue of $5.1 billion as strong demand in its main "
    "business offsets higher costs of raw materials"
)
_JOINT = "Acme Corp and Globex Inc and Initech Ltd agree on a joint venture"
_ENFORCEMENT = "Federal Reserve Board announces final enforcement action against former employee of"


def doc(
    ref: str,
    source: str,
    title: str,
    minutes: int = 0,
    entities: tuple[str, ...] = (),
    event_type: str | None = None,
    host: str | None = None,
) -> Doc:
    return Doc(
        ref=ref,
        source_id=source,
        title=title,
        first_observed_at=T0 + timedelta(minutes=minutes),
        entities=frozenset(entities),
        event_type=event_type,
        host=host,
    )


@dataclass(frozen=True)
class PairCase:
    name: str
    a: Doc
    b: Doc
    expected: Verdict
    why: str  # what a person sees in it
    reason: str = ""  # a phrase the verdict's reason must contain, when the reason is the point


@dataclass(frozen=True)
class ClusterCase:
    name: str
    docs: tuple[Doc, ...]
    groups: frozenset[frozenset[str]]  # the refs of each expected group
    possible: frozenset[frozenset[str]] = frozenset()  # the refs of pairs left for a person
    why: str = ""


PAIR_CASES: tuple[PairCase, ...] = (
    PairCase(
        "syndicated exact copy",
        doc("a", "wire_a", _PROFIT),
        doc("b", "outlet_b", _PROFIT, 10),
        Verdict.DUPLICATE,
        "the same headline from two publishers ten minutes apart is one story",
    ),
    PairCase(
        "trailing publisher name",
        doc("a", "wire_a", _PROFIT),
        doc("b", "outlet_b", _PROFIT + " - Reuters", 10),
        Verdict.DUPLICATE,
        "a suffix naming the wire is syndication evidence, not a difference",
        "same figures and names",
    ),
    PairCase(
        "wire dateline",
        doc("a", "wire_a", _PROFIT),
        doc("b", "outlet_b", "NEW YORK (Reuters) - " + _PROFIT, 10),
        Verdict.DUPLICATE,
        "a dateline is dropped before comparing",
    ),
    PairCase(
        "fullwidth lookalike",
        doc("a", "wire_a", "Shares of Acme Corp rise after it raises full-year profit forecast"),
        doc(
            "b",
            "outlet_b",
            "Shares of Acme Ｃorp rise after it raises full-year profit forecast",
            10,
        ),
        Verdict.DUPLICATE,
        "a fullwidth letter is the same letter once normalized",
    ),
    PairCase(
        "added trailing word",
        doc("a", "wire_a", _PROFIT),
        doc("b", "outlet_b", _PROFIT + " today", 10),
        Verdict.DUPLICATE,
        "one extra word at the end is the same story",
    ),
    PairCase(
        "exactly at the time gate",
        doc("a", "wire_a", _LONG),
        doc("b", "outlet_b", _LONG, 48 * 60),
        Verdict.DUPLICATE,
        "forty-eight hours apart is inside the gate; only more than that is outside",
    ),
    PairCase(
        "same company on both sides",
        doc("a", "wire_a", _LONG, 0, ("issuer-1",)),
        doc("b", "outlet_b", _LONG, 10, ("issuer-1",)),
        Verdict.DUPLICATE,
        "the same text about the same company",
    ),
    PairCase(
        "template headline, different people",
        doc("a", "wire_a", _ENFORCEMENT + " Smith"),
        doc("b", "outlet_b", _ENFORCEMENT + " Jones", 10),
        Verdict.DISTINCT,
        "the text is nearly identical and the subjects are different people",
        "different names",
    ),
    PairCase(
        "template headline, different companies",
        doc("a", "wire_a", _ENFORCEMENT + " Smith", 0, ("issuer-1",)),
        doc("b", "outlet_b", _ENFORCEMENT + " Jones", 0, ("issuer-2",)),
        Verdict.DISTINCT,
        "the same minute and the same words, tied to different companies",
        "different companies",
    ),
    PairCase(
        "figures differ",
        doc("a", "wire_a", _REVENUE),
        doc("b", "outlet_b", _REVENUE.replace("5.1", "5.2"), 10),
        Verdict.DISTINCT,
        "$5.1 billion and $5.2 billion are different facts however alike the words",
        "figures differ",
    ),
    PairCase(
        "clause after a dash is not a publisher",
        doc("a", "wire_a", _PROFIT + " - Shares Jump"),
        doc("b", "outlet_b", _PROFIT + " - Shares Fall", 10),
        Verdict.DISTINCT,
        "only a known wire is dropped from the end; a clause is part of what the headline says",
        "different names",
    ),
    PairCase(
        "same source",
        doc("a", "wire_a", _LONG),
        doc("b", "wire_a", _LONG, 10),
        Verdict.DISTINCT,
        "one publisher repeating itself is a revision or a repeat, not a second source",
        "same source",
    ),
    PairCase(
        "just past the time gate",
        doc("a", "wire_a", _LONG),
        doc("b", "outlet_b", _LONG, 49 * 60),
        Verdict.DISTINCT,
        "identical text two days and an hour apart is a different story",
        "48 hours",
    ),
    PairCase(
        "different event types",
        doc("a", "wire_a", _LONG, 0, (), "EARNINGS_RELEASE"),
        doc("b", "outlet_b", _LONG, 10, (), "GUIDANCE_RAISE"),
        Verdict.DISTINCT,
        "two typed events of different types are different events",
        "different event types",
    ),
    PairCase(
        "unrelated headlines",
        doc("a", "wire_a", _PROFIT),
        doc("b", "outlet_b", "Globex Inc names new chief financial officer after resignation", 5),
        Verdict.DISTINCT,
        "nothing in common",
    ),
    PairCase(
        "two empty headlines",
        doc("a", "wire_a", ""),
        doc("b", "outlet_b", "", 10),
        Verdict.DISTINCT,
        "nothing said is nothing shared, never everything",
    ),
    PairCase(
        "headline in capitals",
        doc("a", "wire_a", _PROFIT),
        doc("b", "outlet_b", _PROFIT.upper(), 10),
        Verdict.POSSIBLE,
        "the words match but capitals hide whether the names do",
        "capitals",
    ),
    PairCase(
        "reworded",
        doc("a", "wire_a", _LONG),
        doc("b", "outlet_b", _LONG.replace("expects", "forecasts"), 10),
        Verdict.POSSIBLE,
        "one word changed in a long headline: probably the same, for a person to say",
        "below 0.8",
    ),
    PairCase(
        "one side states a figure",
        doc("a", "wire_a", _REVENUE),
        doc("b", "outlet_b", _REVENUE.replace(" of $5.1 billion", ""), 10),
        Verdict.POSSIBLE,
        "a figure on one side only cannot be compared",
        "only one headline states figures",
    ),
    PairCase(
        "one side's company known",
        doc("a", "wire_a", _LONG, 0, ("issuer-1",)),
        doc("b", "outlet_b", _LONG, 10),
        Verdict.POSSIBLE,
        "the same text, but only one side is tied to a company",
        "known for only one",
    ),
    PairCase(
        "one extra name",
        doc("a", "wire_a", _JOINT + " in Europe"),
        doc("b", "outlet_b", _JOINT, 10),
        Verdict.POSSIBLE,
        "one place named on one side only",
        "differ by one",
    ),
    PairCase(
        "very short headline",
        doc("a", "wire_a", "Market update"),
        doc("b", "outlet_b", "Market update", 10),
        Verdict.POSSIBLE,
        "two words do not say enough to call two items one story",
        "too short",
    ),
)


def _syndicated(n: int) -> tuple[Doc, ...]:
    suffixes = ("", " - Reuters", "")
    return tuple(
        doc(
            f"copy-{i}",
            f"outlet_{i}",
            ("NEW YORK (Reuters) - " if i == 2 else "") + _LONG + suffixes[i % 3],
            7 * i,
        )
        for i in range(n)
    )


CLUSTER_CASES: tuple[ClusterCase, ...] = (
    ClusterCase(
        "syndicated story",
        _syndicated(3),
        frozenset({frozenset({"copy-0", "copy-1", "copy-2"})}),
        why="three outlets carrying one story, one with a dateline and one with a suffix",
    ),
    ClusterCase(
        "no chain across the time gate",
        (
            doc("early", "outlet_a", _LONG, 0),
            doc("middle", "outlet_b", _LONG, 40 * 60),
            doc("late", "outlet_c", _LONG, 80 * 60),
        ),
        frozenset({frozenset({"early", "middle"})}),
        why="early~middle and middle~late are inside the gate and early~late is not, so the"
        " three are never one group (a chain would drift a story across four days)",
    ),
    ClusterCase(
        "two companies in the same minute",
        (
            doc("acme", "wire_a", _PROFIT, 0, ("issuer-1",), "EARNINGS_RELEASE"),
            doc(
                "globex",
                "wire_b",
                "Globex Inc posts quarterly profit above analyst estimates",
                0,
                ("issuer-2",),
                "EARNINGS_RELEASE",
            ),
        ),
        frozenset(),
        why="time proximity alone never merges anything",
    ),
    ClusterCase(
        "template headline, three companies",
        (
            doc("smith", "wire_a", _ENFORCEMENT + " Smith", 0, ("issuer-1",)),
            doc("jones", "wire_b", _ENFORCEMENT + " Jones", 1, ("issuer-2",)),
            doc("brown", "wire_c", _ENFORCEMENT + " Brown", 2, ("issuer-3",)),
        ),
        frozenset(),
        why="the same words about three different companies are three events",
    ),
    ClusterCase(
        "two stories and one on its own",
        (
            *(doc(f"x{i}", f"outlet_{i}", _LONG, 3 * i) for i in range(3)),
            *(
                doc(
                    f"y{i}",
                    f"outlet_{i}",
                    "Globex Inc names new chief financial officer after resignation",
                    5 + i,
                )
                for i in range(2)
            ),
            doc("z", "outlet_9", "Initech Ltd plans to open a new plant in Ohio next year", 8),
        ),
        frozenset({frozenset({"x0", "x1", "x2"}), frozenset({"y0", "y1"})}),
        why="groups stay apart and the loner is in none",
    ),
    ClusterCase(
        "reworded copy is left for a person",
        (
            doc("a", "outlet_a", _LONG),
            doc("b", "outlet_b", _LONG, 5),
            doc("c", "outlet_c", _LONG.replace("expects", "forecasts"), 9),
        ),
        frozenset({frozenset({"a", "b"})}),
        frozenset({frozenset({"a", "c"}), frozenset({"b", "c"})}),
        why="the group takes only what is certain; the rest is listed as possible, not merged",
    ),
    ClusterCase(
        "capitals copy is left for a person",
        (
            doc("a", "outlet_a", _PROFIT),
            doc("b", "outlet_b", _PROFIT.upper(), 5),
            doc("c", "outlet_c", _PROFIT, 9),
        ),
        frozenset({frozenset({"a", "c"})}),
        frozenset({frozenset({"a", "b"}), frozenset({"b", "c"})}),
        why="a headline whose names cannot be read joins nothing on its own",
    ),
    ClusterCase(
        "one publisher repeating itself",
        tuple(doc(f"r{i}", "wire_a", _LONG, 10 * i) for i in range(3)),
        frozenset(),
        why="repeats from one source are versions, not a story told by several",
    ),
)


def pair_failures() -> list[str]:
    """Where the code disagrees with a labelled pair; a false merge is named first."""

    failures: list[str] = []
    for case in PAIR_CASES:
        forward = score_pair(case.a, case.b)
        backward = score_pair(case.b, case.a)
        said = "; ".join(forward.reasons)
        if forward.verdict is not case.expected:
            kind = "FALSE MERGE" if forward.verdict is Verdict.DUPLICATE else "wrong verdict"
            failures.append(
                f"{kind} in '{case.name}': expected {case.expected.value}, got"
                f" {forward.verdict.value} ({said})"
            )
        elif case.reason and case.reason not in said:
            failures.append(f"'{case.name}': decided for another reason ({said})")
        if backward.verdict is not forward.verdict:
            failures.append(f"'{case.name}': the verdict depends on the order of the pair")
    failures.sort(key=lambda f: not f.startswith("FALSE MERGE"))
    return failures


def cluster_failures() -> list[str]:
    """Where clustering disagrees with a labelled case, in the given order and in reverse."""

    failures: list[str] = []
    for case in CLUSTER_CASES:
        for label, docs in (("", case.docs), (" (reversed)", tuple(reversed(case.docs)))):
            result = cluster(docs)
            groups = {frozenset(d.ref for d in group) for group in result.groups}
            possible = {frozenset((a.ref, b.ref)) for a, b, _score in result.possible}
            if groups != set(case.groups):
                failures.append(
                    f"'{case.name}'{label}: groups {sorted(map(sorted, groups))}, expected"
                    f" {sorted(map(sorted, case.groups))}"
                )
            elif possible != set(case.possible):
                failures.append(
                    f"'{case.name}'{label}: possible {sorted(map(sorted, possible))}, expected"
                    f" {sorted(map(sorted, case.possible))}"
                )
    return failures


__all__ = [
    "CLUSTER_CASES",
    "PAIR_CASES",
    "ClusterCase",
    "PairCase",
    "cluster_failures",
    "doc",
    "pair_failures",
]
