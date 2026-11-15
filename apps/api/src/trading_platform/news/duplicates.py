"""Near-duplicate items and event-cluster candidates (M9.16, M9.17): who published the same story?

Several publishers' items can be about one real-world event (a wire story repeated by a dozen
outlets). M9.16 asks for a baseline built from text similarity, entity overlap, a time gate and
source or syndication evidence, and says to **prefer under-clustering to false merging**; M9.17 adds
that two company events in the same minute are not automatically one event, and that the gates are
time proximity, entity overlap, event-type compatibility and text similarity.

This module decides which pairs of items look like the same story and groups them. It only REPORTS:
nothing here merges, splits or edits an event, because a wrong merge hides a real event and the
decision is a person's (merging is a separate, audited act, M9.17).

A pair passes through gates in an order where the cheapest and the most decisive come first, and
each gate can only make the verdict more cautious:

1. the same source is an edit or a repeat, which version history and exact dedupe already handle;
2. more than 48 hours apart is a different story, however alike the words;
3. two typed events of different types are different events;
4. two items tied to different companies are different events (the template-headline trap);
5. figures that differ are different facts ("$5.1 billion" is not "$5.2 billion"); figures one side
   states and the other lacks cap the verdict at POSSIBLE;
6. proper names that differ are different subjects; one stray name caps at POSSIBLE; a headline in
   capitals has no names to read, so it caps at POSSIBLE too;
7. only then does the text decide: Jaccard similarity of word shingles of the cleaned headlines,
   at least 0.8 for DUPLICATE and at least 0.6 for POSSIBLE.

Time proximity alone never merges anything. Only one side's company being known caps at POSSIBLE,
and so does a headline of fewer than four words. A group is a set of items every pair of which is
DUPLICATE (no chains: A like B and B like C does not make A like C), so a group can only be as
loose as its tightest pair.

Wire datelines and trailing publisher names are stripped before comparison and reported as
syndication EVIDENCE; they are never used to decide.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from functools import lru_cache
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.news.derived import DERIVED_SOURCES
from trading_platform.news.models import (
    EventEntityLink,
    MarketEvent,
    MarketEventNews,
    NewsItem,
    NewsRevision,
)
from trading_platform.news.similarity import (
    bands,
    figures,
    hamming,
    jaccard,
    minhash,
    names,
    shingles,
    shouting,
    simhash,
    strip_syndication,
    tokens,
)

TIME_GATE = timedelta(hours=48)
DUPLICATE_SIMILARITY = 0.8
POSSIBLE_SIMILARITY = 0.6
NAME_SIMILARITY = 0.75  # name sets this alike, differing by one name, are a POSSIBLE at best
MAX_CANDIDATES = 1_000_000  # pairs of distinct headlines compared in one report
MAX_DOCS = 20_000  # items compared in one report; the newest, when the window holds more
MIN_WORDS = 4  # a shorter headline ("Market update") does not say enough to call two the same


class Verdict(StrEnum):
    DUPLICATE = "DUPLICATE"  # the same story: a candidate for a person to merge
    POSSIBLE = "POSSIBLE"  # looks alike but something differs: for a person to look at
    DISTINCT = "DISTINCT"  # different stories


@dataclass(frozen=True)
class Doc:
    """What the comparison needs of an item: its headline and where, when and about whom it was."""

    ref: str
    source_id: str
    title: str
    first_observed_at: datetime
    # the companies and instruments its event is tied to; empty means not known, not "none"
    entities: frozenset[str] = frozenset()
    event_type: str | None = None
    host: str | None = None


@dataclass(frozen=True)
class PairScore:
    verdict: Verdict
    similarity: float  # exact Jaccard of the word shingles of the cleaned headlines
    simhash_distance: int  # Hamming distance of the 64-bit fingerprints: supporting evidence
    reasons: tuple[str, ...]  # what decided it, or what held it back from DUPLICATE
    evidence: tuple[str, ...]  # syndication evidence: never decisive


@dataclass(frozen=True)
class _Prepared:
    cleaned: str
    words: tuple[str, ...]
    shingle_set: frozenset[str]
    figure_set: frozenset[str]
    name_set: frozenset[str]
    wires: tuple[str, ...]
    fingerprint: int
    signature: tuple[int, ...]


@lru_cache(maxsize=4096)  # a headline is prepared once however many pairs it is in
def _prepare(title: str) -> _Prepared:
    cleaned, wires = strip_syndication(title)
    words = tokens(cleaned)
    shingle_set = shingles(words)
    return _Prepared(
        cleaned=cleaned,
        words=tuple(words),
        shingle_set=shingle_set,
        figure_set=figures(words),
        name_set=names(cleaned),
        wires=wires,
        fingerprint=simhash(words),
        signature=minhash(shingle_set),
    )


def _distinct(reason: str, similarity: float = 0.0, distance: int = 64) -> PairScore:
    return PairScore(Verdict.DISTINCT, similarity, distance, (reason,), ())


def _gate(a: Doc, b: Doc) -> PairScore | None:
    """The gates that need no text: a refusal, or None when the text has to decide."""

    if a.source_id == b.source_id:
        return _distinct("same source: an edit or a repeat, handled by versions and exact dedupe")
    if abs(a.first_observed_at - b.first_observed_at) > TIME_GATE:
        return _distinct("more than 48 hours apart")
    if a.event_type and b.event_type and a.event_type != b.event_type:
        return _distinct(f"different event types ({a.event_type}, {b.event_type})")
    if a.entities and b.entities and a.entities.isdisjoint(b.entities):
        return _distinct("tied to different companies")
    return None


def score_pair(a: Doc, b: Doc) -> PairScore:
    """Whether two items look like the same story. Symmetric."""

    return _gate(a, b) or _judge(a, b, _prepare(a.title), _prepare(b.title))


def _text_screen(pa: _Prepared, pb: _Prepared, similarity: float) -> tuple[str | None, list[str]]:
    """What two headlines say on their own: the reason they are different stories, or else what
    holds them back from being certain. Nothing here depends on who published them or when, so it
    is decided once per pair of distinct headlines, however many items carry them."""

    if similarity < POSSIBLE_SIMILARITY:
        return f"the headlines differ too much ({similarity:.2f})", []
    caps: list[str] = []
    if pa.figure_set != pb.figure_set:
        if pa.figure_set and pb.figure_set:
            return "the figures differ", []
        caps.append("only one headline states figures")
    if min(len(pa.words), len(pb.words)) < MIN_WORDS:
        caps.append("a headline too short to tell stories apart")
    if shouting(pa.cleaned) or shouting(pb.cleaned):
        caps.append("a headline in capitals has no names to compare")
    else:
        differing = pa.name_set ^ pb.name_set
        if differing:
            close = jaccard(pa.name_set, pb.name_set) >= NAME_SIMILARITY
            if len(differing) <= 1 and close:
                caps.append(f"the names differ by one ({next(iter(differing))})")
            else:
                return "different names (" + ", ".join(sorted(differing)) + ")", []
    return None, caps


def _judge(a: Doc, b: Doc, pa: _Prepared, pb: _Prepared) -> PairScore:
    """The verdict on the text of two items that passed the gates."""

    similarity = jaccard(pa.shingle_set, pb.shingle_set)
    distance = hamming(pa.fingerprint, pb.fingerprint)
    different, caps = _text_screen(pa, pb, similarity)
    if different:
        return _distinct(different, similarity, distance)
    if bool(a.entities) != bool(b.entities):
        caps.append("the company is known for only one of them")
    evidence = [f"names the wire {w}" for w in pa.wires + pb.wires]
    if a.host and b.host:
        evidence.append("the same site" if a.host == b.host else "different sites")
    if similarity >= DUPLICATE_SIMILARITY and not caps:
        return PairScore(
            Verdict.DUPLICATE,
            similarity,
            distance,
            (f"text {similarity:.2f}, same figures and names",),
            tuple(evidence),
        )
    why = caps or [f"text {similarity:.2f} is below {DUPLICATE_SIMILARITY}"]
    return PairScore(Verdict.POSSIBLE, similarity, distance, tuple(why), tuple(evidence))


@dataclass
class Clusters:
    """Groups of items that are all the same story, and the pairs that only might be."""

    groups: list[tuple[Doc, ...]] = field(default_factory=list)
    possible: list[tuple[Doc, Doc, PairScore]] = field(default_factory=list)
    # False when the window held so many look-alike headlines that the search stopped at
    # MAX_CANDIDATES pairs: what is reported is still true, but it may be missing groups
    complete: bool = True


def _candidate_pairs(
    prepared: Sequence[_Prepared], limit: int = MAX_CANDIDATES
) -> tuple[set[tuple[int, int]], bool]:
    """Index pairs that share a whole locality-sensitive band: the only pairs worth scoring, and
    whether the search was allowed to finish (it stops at ``limit`` pairs)."""

    buckets: dict[tuple[int, tuple[int, ...]], list[int]] = defaultdict(list)
    for index, item in enumerate(prepared):
        for key in bands(item.signature):
            buckets[key].append(index)
    pairs: set[tuple[int, int]] = set()
    for members in buckets.values():
        for i, left in enumerate(members):
            for right in members[i + 1 :]:
                pairs.add((left, right))
                if len(pairs) >= limit:
                    return pairs, False
    return pairs, True


def cluster(docs: Sequence[Doc]) -> Clusters:
    """Group ``docs`` into stories. A group admits an item only if it is a DUPLICATE of every member
    already in it, and joins two groups only if every cross pair is. Deterministic."""

    ordered = sorted(docs, key=lambda d: (d.first_observed_at, d.ref))
    prepared = [_prepare(d.title) for d in ordered]  # once per headline, not once per pair
    scored: dict[tuple[int, int], PairScore] = {}

    def record(i: int, j: int) -> PairScore:
        """Judge a pair of items once; it is kept under the earlier item first, whichever way it
        was asked, so a pair is never held (or listed) twice."""

        key = (i, j) if i < j else (j, i)
        if key not in scored:
            scored[key] = _gate(ordered[key[0]], ordered[key[1]]) or _judge(
                ordered[key[0]], ordered[key[1]], prepared[key[0]], prepared[key[1]]
            )
        return scored[key]

    # A wire story carried by a dozen outlets is a dozen items and ONE headline, and a flood of
    # template headlines is thousands of items and a few thousand headlines: the text is compared
    # once per pair of distinct headlines, and only the items of headlines that could be the same
    # story are then judged one against another.
    carried_by: dict[str, list[int]] = defaultdict(list)
    for index, item in enumerate(prepared):
        carried_by[item.cleaned].append(index)
    headlines = list(carried_by.values())
    texts = [prepared[items[0]] for items in headlines]
    for items in headlines:
        for n, left in enumerate(items):
            for right in items[n + 1 :]:
                record(left, right)
    candidates, complete = _candidate_pairs(texts, limit=MAX_CANDIDATES)
    for a, b in candidates:
        similarity = jaccard(texts[a].shingle_set, texts[b].shingle_set)
        if _text_screen(texts[a], texts[b], similarity)[0] is not None:
            continue  # different stories whoever carried them: no item pair needs judging
        for left in headlines[a]:
            for right in headlines[b]:
                record(left, right)

    def verdict(i: int, j: int) -> Verdict:
        return record(i, j).verdict

    edges = sorted(
        (key for key, s in scored.items() if s.verdict is Verdict.DUPLICATE),
        key=lambda key: (-scored[key].similarity, key),
    )
    group_of: dict[int, int] = {}
    groups: list[list[int]] = []
    for i, j in edges:
        gi, gj = group_of.get(i), group_of.get(j)
        if gi is None and gj is None:
            group_of[i] = group_of[j] = len(groups)
            groups.append([i, j])
        elif gi is not None and gj is None:
            if all(verdict(j, m) is Verdict.DUPLICATE for m in groups[gi]):
                groups[gi].append(j)
                group_of[j] = gi
        elif gj is not None and gi is None:
            if all(verdict(i, m) is Verdict.DUPLICATE for m in groups[gj]):
                groups[gj].append(i)
                group_of[i] = gj
        elif gi is not None and gj is not None and gi != gj:
            if all(verdict(a, b) is Verdict.DUPLICATE for a in groups[gi] for b in groups[gj]):
                groups[gi].extend(groups[gj])
                for m in groups[gj]:
                    group_of[m] = gi
                groups[gj] = []
    result = Clusters(complete=complete)
    result.groups = [tuple(ordered[m] for m in sorted(members)) for members in groups if members]
    result.groups.sort(key=lambda g: (g[0].first_observed_at, g[0].ref))
    # a group holds only DUPLICATE pairs, so no pair that is merely POSSIBLE is ever inside one
    for (i, j), score in sorted(scored.items()):
        if score.verdict is Verdict.POSSIBLE:
            result.possible.append((ordered[i], ordered[j], score))
    return result


async def load_docs(
    session: AsyncSession,
    since: datetime,
    until: datetime | None = None,
    limit: int = MAX_DOCS,
) -> list[Doc]:
    """Publisher items first observed in the window (the newest ``limit`` of them), with their
    headline as first seen (the version that existed when they became known), the companies and the
    type of the event they started, and the site they live on. Items from derived sources (the SEC
    filing bridge) are not compared."""

    statement = (
        select(NewsItem, NewsRevision.title)
        .join(
            NewsRevision,
            (NewsRevision.news_id == NewsItem.news_id) & (NewsRevision.revision_number == 1),
        )
        .where(
            NewsItem.first_observed_at >= since,
            NewsItem.source_id.not_in(list(DERIVED_SOURCES)),
        )
        .order_by(NewsItem.first_observed_at.desc(), NewsItem.news_id.desc())
        .limit(limit)
    )
    if until is not None:
        statement = statement.where(NewsItem.first_observed_at <= until)
    rows = (await session.execute(statement)).all()
    if not rows:
        return []
    news_ids = [item.news_id for item, _title in rows]
    events = {
        news_id: (event_id, event_type)
        for news_id, event_id, event_type in (
            await session.execute(
                select(MarketEventNews.news_id, MarketEvent.event_id, MarketEvent.event_type)
                .join(MarketEvent, MarketEvent.event_id == MarketEventNews.event_id)
                .where(MarketEventNews.news_id.in_(news_ids))
            )
        ).all()
    }
    entities: dict[object, set[str]] = defaultdict(set)
    for event_id, issuer_id, instrument_id in (
        await session.execute(
            select(
                EventEntityLink.event_id, EventEntityLink.issuer_id, EventEntityLink.instrument_id
            ).where(
                EventEntityLink.event_id.in_([e for e, _t in events.values()]),
                EventEntityLink.retracted_at.is_(None),
            )
        )
    ).all():
        entities[event_id].add(str(issuer_id or instrument_id))
    docs: list[Doc] = []
    for item, title in rows:
        event_id, event_type = events.get(item.news_id, (None, None))
        host = urlsplit(item.canonical_url).hostname if item.canonical_url else None
        docs.append(
            Doc(
                ref=str(item.news_id),
                source_id=item.source_id,
                title=title,
                first_observed_at=item.first_observed_at,
                entities=frozenset(entities.get(event_id, ())) if event_id else frozenset(),
                event_type=event_type,
                host=host,
            )
        )
    return docs


__all__ = [
    "DUPLICATE_SIMILARITY",
    "MAX_CANDIDATES",
    "MAX_DOCS",
    "POSSIBLE_SIMILARITY",
    "TIME_GATE",
    "Clusters",
    "Doc",
    "PairScore",
    "Verdict",
    "cluster",
    "load_docs",
    "score_pair",
]
