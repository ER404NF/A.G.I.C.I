"""Text similarity for near-duplicate detection (M9.16): normalization, shingles, MinHash, SimHash.

M9.16 starts "without paid embeddings" and asks for Unicode normalization, title normalization,
token shingles, SimHash/MinHash, entity overlap, a time gate and source/syndication evidence, and
says to prefer under-clustering to false merging. This module is the text half: pure functions of
strings, no database, no clock, and deterministic (fixed hash seeds), so the same headlines give the
same answer on every machine and every run. The gates that decide what a similarity MEANS (entities,
figures, time) are in ``duplicates.py``.

Two ideas matter more than the hashes:

* **Numbers are not noise.** "Acme reports revenue of $5.1 billion" and "$5.2 billion" share almost
  every word and are different facts, so figures are kept as tokens and compared on their own.
* **Template headlines are the trap.** "Federal Reserve Board announces enforcement action against
  X" and "... against Y" are nearly identical text about different events, so proper names are
  compared on their own as well, and a difference in them decides.

MinHash gives an estimate of the Jaccard similarity of two shingle sets and a way to find candidate
pairs among many items without comparing every pair (locality-sensitive banding); the exact Jaccard
is what scoring uses. SimHash is a second, independent view (a 64-bit fingerprint whose Hamming
distance shrinks as texts converge) used as supporting evidence.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Sequence

SHINGLE = 3  # words per shingle
PERMUTATIONS = 64  # MinHash signature length
BANDS = 16  # LSH bands of PERMUTATIONS // BANDS rows: candidates share a band exactly

# a number, with decimals, thousands separators and an optional percent sign; or a word
_TOKEN = re.compile(r"\d+(?:[.,]\d+)*%?|[^\W\d_]+(?:'[^\W\d_]+)?")
# a wire dateline ("NEW YORK (Reuters) -") and a trailing publisher ("- Reuters", "| Bloomberg")
_DATELINE = re.compile(r"^\s*[A-Z][A-Z .,/'-]{1,40}\((?P<wire>[A-Za-z .&]{2,30})\)\s*[-–—:]\s*")
_SUFFIX = re.compile(r"\s+[-–—|]\s+(?P<wire>[A-Z][A-Za-z.&']*(?: [A-Z][A-Za-z.&']*){0,3})\s*$")
# Only a publisher on this list is stripped from the end of a headline. A clause after a dash
# ("... - Shares Jump" against "... - Shares Fall") is part of what the headline says, and stripping
# it would make two different stories identical.
WIRES: tuple[str, ...] = (
    "Reuters",
    "Bloomberg",
    "AP",
    "Associated Press",
    "AFP",
    "Dow Jones",
    "MarketWatch",
    "Yahoo Finance",
    "CNBC",
    "Financial Times",
    "FT",
    "Wall Street Journal",
    "The Wall Street Journal",
    "WSJ",
    "Business Wire",
    "PR Newswire",
    "GlobeNewswire",
    "Seeking Alpha",
    "Investing.com",
    "Benzinga",
    "Barron's",
    "Forbes",
    "Morningstar",
    "Nasdaq",
    "TipRanks",
    "Zacks",
    "The Guardian",
    "BBC",
    "BBC News",
    "Al Jazeera",
    "Anadolu Agency",
)
_WIRE_KEYS = frozenset(name.casefold() for name in WIRES)
# capitalized words that are not names of anything
_NOT_NAMES = frozenset(
    "A An And As At But By For From In Into Is Of On Or The To With After Before Over Under "
    "January February March April May June July August September October November December "
    "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
)
_CAPITALIZED = re.compile(r"\b(?:[A-Z][a-z]+|[A-Z]{2,})\b")


def strip_syndication(text: str) -> tuple[str, tuple[str, ...]]:
    """The headline without a wire dateline or a trailing publisher name, and the wires that were
    named. The wires are evidence of syndication; they are never used to decide anything."""

    wires: list[str] = []
    stripped = text.strip()
    dateline = _DATELINE.match(stripped)
    if dateline:
        wires.append(dateline.group("wire").strip())
        stripped = stripped[dateline.end() :]
    suffix = _SUFFIX.search(stripped)
    if suffix and suffix.group("wire").strip().casefold() in _WIRE_KEYS:
        wires.append(suffix.group("wire").strip())
        stripped = stripped[: suffix.start()]
    return stripped, tuple(wires)


def normalize(text: str) -> str:
    """NFKC and case folded, as a reader would compare: fullwidth and compatibility forms fold."""

    return unicodedata.normalize("NFKC", text).casefold()


def tokens(text: str) -> list[str]:
    """Words and figures, in order, from the normalized text. A figure keeps its digits, separators
    and percent sign ("5.1", "0.3%"); thousands separators are kept as written."""

    return _TOKEN.findall(normalize(text))


def shingles(words: Sequence[str], size: int = SHINGLE) -> frozenset[str]:
    """Runs of ``size`` words. A text shorter than that is one shingle of everything it has."""

    if not words:
        return frozenset()
    if len(words) < size:
        return frozenset({" ".join(words)})
    return frozenset(" ".join(words[i : i + size]) for i in range(len(words) - size + 1))


def jaccard(a: Collection[str], b: Collection[str]) -> float:
    """|A and B| over |A or B|; two empty sets share nothing (0.0), never everything."""

    left, right = set(a), set(b)
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def figures(words: Sequence[str]) -> frozenset[str]:
    """The numbers among the tokens: the facts a headline states."""

    return frozenset(w for w in words if w[0].isdigit())


def shouting(original: str) -> bool:
    """A headline mostly in capitals has no case left to tell a name from any other word, so its
    names are unknown (which is not the same as having none)."""

    letters = [c for c in original if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) / len(letters) >= 0.7


def names(original: str) -> frozenset[str]:
    """Proper-noun tokens: capitalized words that are not the first word of the headline and are not
    common function or calendar words, case folded. From the text with its case, because case is the
    signal ("Target" the company, "target" the word); compatibility forms (fullwidth) fold first."""

    if shouting(original):
        return frozenset()
    original = unicodedata.normalize("NFKC", original)
    found = _CAPITALIZED.findall(original)
    first = _TOKEN.search(original)
    head = first.group(0) if first else ""
    return frozenset(
        w.casefold()
        for i, w in enumerate(found)
        if w not in _NOT_NAMES and not (i == 0 and w == head)
    )


# -- MinHash ------------------------------------------------------------------------------------
def _hash64(seed: int, value: str) -> int:
    digest = hashlib.blake2b(
        value.encode(), digest_size=8, salt=seed.to_bytes(8, "little")
    ).digest()
    return int.from_bytes(digest, "little")


def minhash(shingle_set: Collection[str]) -> tuple[int, ...]:
    """A signature: for each of ``PERMUTATIONS`` seeded hashes, the smallest hash over the shingles.
    The fraction of positions two signatures share estimates the Jaccard similarity of the sets."""

    if not shingle_set:
        return tuple([0] * PERMUTATIONS)
    return tuple(min(_hash64(seed, s) for s in shingle_set) for seed in range(PERMUTATIONS))


def minhash_estimate(a: Sequence[int], b: Sequence[int]) -> float:
    return sum(1 for x, y in zip(a, b, strict=True) if x == y) / len(a)


def bands(signature: Sequence[int]) -> list[tuple[int, tuple[int, ...]]]:
    """The LSH keys of a signature: two items that share a whole band are a candidate pair."""

    rows = len(signature) // BANDS
    return [(i, tuple(signature[i * rows : (i + 1) * rows])) for i in range(BANDS)]


# -- SimHash ------------------------------------------------------------------------------------
def simhash(words: Sequence[str]) -> int:
    """A 64-bit fingerprint: each bit is the sign of the weighted vote of the words' hashes."""

    if not words:
        return 0
    votes = [0] * 64
    for word, weight in Counter(words).items():
        h = _hash64(0, word)
        for bit in range(64):
            votes[bit] += weight if (h >> bit) & 1 else -weight
    return sum(1 << bit for bit in range(64) if votes[bit] > 0)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


__all__ = [
    "BANDS",
    "PERMUTATIONS",
    "SHINGLE",
    "WIRES",
    "bands",
    "figures",
    "hamming",
    "jaccard",
    "minhash",
    "minhash_estimate",
    "names",
    "normalize",
    "shingles",
    "shouting",
    "simhash",
    "strip_syndication",
    "tokens",
]
