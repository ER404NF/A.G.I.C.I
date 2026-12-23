"""Reading RSS and Atom feeds into items (M9.4, M9.37, M9.40).

A feed is a document from outside the process, so the parser is small and distrustful:

* a size cap, and a document that declares ENTITIES is refused outright (no external entity
  resolution, no network DTD, no entity expansion: M8.92's rules apply to every XML we read)
* RSS 2.0 (``item``), Atom (``entry``) and RSS 1.0 / RDF (``item`` with ``dc:date``), which is what
  the central banks' feeds tend to use
* an entry without a title is skipped and counted, never invented; one bad entry never loses the
  rest of the feed
* nothing is fetched, followed or rendered: links are returned as the text the feed gave, and the
  URL rules in ``domain/urls.py`` decide later whether one is storable
* summaries are cut to a configured length (a snippet, not an article: ADR-0032)

The parser only reads. Timestamps stay as the publisher's text; normalization is
``domain/timestamps.py``'s job and needs the source's declared zone, which this module does
not know.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from xml.etree.ElementTree import Element

from trading_platform.news.ingestion import IncomingItem

MAX_FEED_BYTES = 8 * 1024 * 1024
DEFAULT_SUMMARY_CHARS = 1000

_ATOM = "{http://www.w3.org/2005/Atom}"
_DC = "{http://purl.org/dc/elements/1.1/}"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_XML = "{http://www.w3.org/XML/1998/namespace}"
_RSS1 = "{http://purl.org/rss/1.0/}"
_CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
# a tag starts with a letter or a slash and a letter (or is a comment): "a < b" is not one
_TAGS = re.compile(r"<(?:/?[A-Za-z][^>]*|!--.*?--)>", re.DOTALL)
_SPACE = re.compile(r"\s+")


class FeedParseError(ValueError):
    """The bytes are not a feed this system will read."""


@dataclass(frozen=True)
class ParsedFeed:
    kind: str  # RSS | ATOM | RDF
    title: str | None
    language: str | None
    items: tuple[IncomingItem, ...]
    skipped: int  # entries dropped for having no title


def _text(element: Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def _entities(text: str) -> str:
    """Character references the XML parser left as text (a feed that escaped its text twice, as
    the Federal Reserve's descriptions do: ``Board&#39;s``) become the characters they stand for.
    Decoded once, so what was escaped twice on purpose is still left escaped once."""

    return html.unescape(text) if "&" in text else text


def _plain(markup: str | None, limit: int) -> str | None:
    """A summary as plain text: tags removed, character references decoded, whitespace collapsed,
    cut to ``limit``."""

    if not markup:
        return None
    # tags first (real ones), then references, then tags again for markup that was escaped twice
    text = _TAGS.sub(" ", _entities(_TAGS.sub(" ", markup)))
    text = _SPACE.sub(" ", text).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _atom_link(entry: Element) -> str | None:
    best: str | None = None
    for link in entry.findall(f"{_ATOM}link"):
        href = (link.get("href") or "").strip()
        if not href:
            continue
        rel = link.get("rel", "alternate")
        if rel == "alternate":
            return href
        best = best or href
    return best


def _rss_item(item: Element, language: str | None, limit: int) -> IncomingItem | None:
    title = _text(item.find("title"))
    if title is None:
        return None
    title = _entities(title)
    guid = _text(item.find("guid"))
    link = _text(item.find("link"))
    return IncomingItem(
        title=title,
        source_item_id=guid,
        url=link,
        summary=_plain(
            _text(item.find("description")) or _text(item.find(f"{_CONTENT}encoded")), limit
        ),
        language=language,
        published_at=_text(item.find("pubDate")) or _text(item.find(f"{_DC}date")),
    )


def _rdf_item(item: Element, language: str | None, limit: int) -> IncomingItem | None:
    title = _text(item.find("title"))
    if title is None:
        return None
    title = _entities(title)
    return IncomingItem(
        title=title,
        source_item_id=(item.get(f"{_RDF}about") or "").strip() or None,
        url=_text(item.find("link")),
        summary=_plain(_text(item.find("description")), limit),
        language=language or _text(item.find(f"{_DC}language")),
        published_at=_text(item.find(f"{_DC}date")),
    )


def _atom_entry(entry: Element, language: str | None, limit: int) -> IncomingItem | None:
    title = _plain(_text(entry.find(f"{_ATOM}title")), 500)
    if title is None:
        return None
    return IncomingItem(
        title=title,
        source_item_id=_text(entry.find(f"{_ATOM}id")),
        url=_atom_link(entry),
        summary=_plain(
            _text(entry.find(f"{_ATOM}summary")) or _text(entry.find(f"{_ATOM}content")), limit
        ),
        language=entry.get(f"{_XML}lang") or language,
        published_at=_text(entry.find(f"{_ATOM}published")) or _text(entry.find(f"{_ATOM}updated")),
        source_updated_at=_text(entry.find(f"{_ATOM}updated")),
    )


def _collect(
    elements: list[Element],
    read: Callable[[Element, str | None, int], IncomingItem | None],
    language: str | None,
    limit: int,
) -> tuple[tuple[IncomingItem, ...], int]:
    """Read every entry; an entry the reader rejects is counted, not allowed to cost the others."""

    items: list[IncomingItem] = []
    skipped = 0
    for element in elements:
        parsed = read(element, language, limit)
        if parsed is None:
            skipped += 1
        else:
            items.append(parsed)
    return tuple(items), skipped


def parse_feed(content: bytes, *, summary_chars: int = DEFAULT_SUMMARY_CHARS) -> ParsedFeed:
    if len(content) > MAX_FEED_BYTES:
        raise FeedParseError("the feed is larger than the size limit")
    head = content[:4096].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html")):
        raise FeedParseError("this is a web page, not a feed (a block or challenge page?)")
    if b"<!entity" in content.lower():
        raise FeedParseError("feeds that declare entities are refused")
    try:
        root = ET.fromstring(content)  # noqa: S314 - entity declarations are refused above
    except ET.ParseError as exc:
        raise FeedParseError(f"the feed is not well-formed XML: {exc}") from exc
    except (LookupError, ValueError) as exc:  # an encoding this parser does not have
        raise FeedParseError(f"the feed's encoding cannot be read: {exc}") from exc

    if root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise FeedParseError("an RSS document with no channel")
        language = _text(channel.find("language"))
        items, skipped = _collect(channel.findall("item"), _rss_item, language, summary_chars)
        return ParsedFeed("RSS", _text(channel.find("title")), language, items, skipped)
    if root.tag == f"{_ATOM}feed":
        language = root.get(f"{_XML}lang")
        items, skipped = _collect(
            root.findall(f"{_ATOM}entry"), _atom_entry, language, summary_chars
        )
        return ParsedFeed("ATOM", _text(root.find(f"{_ATOM}title")), language, items, skipped)
    if root.tag == f"{_RDF}RDF":
        channel = root.find(f"{_RSS1}channel")
        language = _text(channel.find(f"{_DC}language")) if channel is not None else None
        elements = root.findall(f"{_RSS1}item") + root.findall("item")
        for element in elements:
            # RSS 1.0 items live in the RSS namespace: strip it so the reader below applies
            for child in element.iter():
                if child.tag.startswith(_RSS1):
                    child.tag = child.tag.removeprefix(_RSS1)
        items, skipped = _collect(elements, _rdf_item, language, summary_chars)
        title = _text(channel.find(f"{_RSS1}title")) if channel is not None else None
        return ParsedFeed("RDF", title, language, items, skipped)
    raise FeedParseError(f"not an RSS, Atom or RDF feed (root element {root.tag!r})")
