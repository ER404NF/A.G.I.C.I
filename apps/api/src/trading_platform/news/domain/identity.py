"""Exact identity signals for news items (M9.15, M9.16).

A NewsItem is ONE source's published item (M9.10). Two observations are the same item when they come
from the same source and share a stable identity, never because two different publishers ran similar
words: that is syndication, and it is evidence about an EVENT, handled later by clustering where
"under-clustering is preferred to false merging" (M9.16). So the exact signals here are:

* source id + source item id          the publisher's own key, when it has one (strongest)
* source id + canonical URL           the same page from the same source
* payload hash                        the same bytes (a re-fetch of an unchanged item)
* normalized title hash               the same headline; only ever evidence, never an identity alone

``content_hash`` is what a REVISION compares: the title and summary that were published. A change in
either makes a new revision, and a re-fetch of an unchanged item does not (M9.11, M9.18).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

_WHITESPACE = re.compile(r"\s+")
# punctuation that decorates a headline without changing it: quotes, dashes, trailing marks
_EDGE_PUNCT = " \t\r\n\"'`“”‘’«»‹›.,;:!?-–—…|()[]{}"


def normalize_title(title: str) -> str:
    """Unicode-normalized, case-folded, whitespace-collapsed, edge punctuation trimmed. Letters and
    digits inside the headline are untouched, so headlines differing by a word stay different."""

    text = unicodedata.normalize("NFKC", title).casefold()
    text = _WHITESPACE.sub(" ", text).strip(_EDGE_PUNCT)
    return _WHITESPACE.sub(" ", text)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def title_hash(title: str) -> str:
    return sha256_hex(normalize_title(title).encode("utf-8"))


def payload_hash(payload: bytes) -> str:
    return sha256_hex(payload)


def content_hash(title: str, summary: str | None) -> str:
    """What a revision compares: the published title and summary, normalized for case-folding and
    whitespace only. The separator cannot occur in either part, so ("a b", "") differs from
    ("a", "b")."""

    parts = (unicodedata.normalize("NFKC", title).strip(), (summary or "").strip())
    cleaned = [_WHITESPACE.sub(" ", p) for p in parts]
    return sha256_hex("\x1f".join(cleaned).encode("utf-8"))


class SameItem(StrEnum):
    BY_SOURCE_ITEM_ID = "BY_SOURCE_ITEM_ID"
    BY_CANONICAL_URL = "BY_CANONICAL_URL"
    NEW = "NEW"


@dataclass(frozen=True)
class KnownItem:
    news_id: str
    source_id: str
    source_item_id: str | None
    canonical_url: str | None


@dataclass(frozen=True)
class Resolution:
    verdict: SameItem
    news_id: str | None
    reason: str


def resolve_item(
    source_id: str,
    source_item_id: str | None,
    canonical_url: str | None,
    known: list[KnownItem],
) -> Resolution:
    """Is this observation an item we already hold? Only items of the SAME source are candidates.

    The publisher's own item id wins. A canonical URL is the fallback, but only for an item that has
    no id of its own to disagree with: if both sides carry ids and the ids differ they are different
    items even at one URL (a live blog reusing a page), and nothing is merged.
    """

    mine = [k for k in known if k.source_id == source_id]
    if source_item_id is not None:
        for item in mine:
            if item.source_item_id == source_item_id:
                return Resolution(SameItem.BY_SOURCE_ITEM_ID, item.news_id, "same source item id")
    if canonical_url is not None:
        matches = [
            item
            for item in mine
            if item.canonical_url == canonical_url
            and (source_item_id is None or item.source_item_id is None)
        ]
        if len(matches) == 1:
            return Resolution(SameItem.BY_CANONICAL_URL, matches[0].news_id, "same canonical URL")
        if len(matches) > 1:
            return Resolution(
                SameItem.NEW, None, "several items share this URL: not merged without an id"
            )
    return Resolution(SameItem.NEW, None, "no identity signal matched")
