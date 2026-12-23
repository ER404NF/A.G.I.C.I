"""Filing documents as untrusted content (M8.85-M8.87, M8.91, M8.93; tests 108-110).

Nothing here renders, executes or follows anything in a document. HTML is reduced to TEXT: scripts,
styles and embedded objects are dropped, no attribute survives, and no link is kept or fetched. The
text is cut at structural boundaries (headings, paragraphs, table rows) so a later reader can cite
where a sentence or a number came from. Numbers read from a table are NOT canonical fundamentals
(M8.87): they are provenance for a human.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from decimal import Decimal
from html.parser import HTMLParser

MAX_HTML_BYTES = 100 * 1024 * 1024  # M8.93
MAX_PDF_BYTES = 250 * 1024 * 1024
MAX_CHUNK_CHARS = 4000

_DROPPED = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "applet",
        "noscript",
        "template",
        "svg",
        "head",
    }
)
# ``embed`` is absent on purpose: it has no end tag and no text, so "dropping" it lost the rest
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
_HEADINGS = {f"h{n}": n for n in range(1, 7)}
_BLOCKS = frozenset({"p", "div", "li", "br", "section", "article", "table", "caption", "pre"})


class DocumentRejectedError(ValueError):
    """The document is too large or not of a type this platform reads."""


def sniff_mime(content: bytes) -> str:
    """The type the bytes are, whatever anyone says they are."""

    head = content[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"PK\x03\x04"):
        return "application/zip"
    if head.startswith((b"<!doctype html", b"<html")) or b"<html" in head:
        return "text/html"
    if head.startswith(b"<?xml") or head.startswith(b"<xbrl"):
        return "application/xml"
    if b"\x00" in content[:4096]:
        return "application/octet-stream"
    return "text/plain"


_EQUIVALENT = {
    "text/xml": "application/xml",
    "application/xhtml+xml": "text/html",
    "application/x-zip-compressed": "application/zip",
}


def mime_mismatch(declared: str | None, detected: str) -> bool:
    """True when a declared type contradicts the bytes. No declaration is not a contradiction."""

    if not declared:
        return False
    stated = declared.split(";")[0].strip().lower()
    stated = _EQUIVALENT.get(stated, stated)
    if stated == "application/octet-stream":
        return False
    return stated != detected


def check_size(content: bytes, detected: str) -> None:
    limit = MAX_PDF_BYTES if detected == "application/pdf" else MAX_HTML_BYTES
    if len(content) > limit:
        raise DocumentRejectedError(f"{detected} documents are limited to {limit} bytes")


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    section_path: str
    locator: str
    text: str
    cells: tuple[str, ...] = ()  # a table row's raw cell text
    values: tuple[str | None, ...] = ()  # the number each cell reads as, or None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def cell_number(text: str) -> str | None:
    """``(1,234)`` -> ``-1234``. None for anything that is not plainly one number."""

    cleaned = text.replace("\xa0", " ").strip().lstrip("$€£₺").strip()
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1]
    cleaned = cleaned.replace(",", "").replace("$", "").strip()
    # plain digits only: "1E+999999999" is a number to Decimal and a billion characters as text
    if not _NUMBER.fullmatch(cleaned):
        return None
    value = Decimal(cleaned)
    return format(-value if negative else value, "f")


@dataclass
class _Extractor(HTMLParser):
    chunks: list[Chunk] = field(default_factory=list)
    headings: list[tuple[int, str]] = field(default_factory=list)
    buffer: list[str] = field(default_factory=list)
    row: list[str] | None = None
    dropped: int = 0
    heading_level: int = 0
    tables: int = 0
    rows: int = 0
    paragraphs: int = 0

    def __post_init__(self) -> None:
        super().__init__(convert_charrefs=True)

    @property
    def path(self) -> str:
        return " > ".join(title for _, title in self.headings)

    def _take(self) -> str:
        text = " ".join("".join(self.buffer).split())
        self.buffer = []
        return text

    def _emit(
        self,
        text: str,
        locator: str,
        cells: tuple[str, ...] = (),
        values: tuple[str | None, ...] = (),
    ) -> None:
        for start in range(0, len(text), MAX_CHUNK_CHARS):
            piece = text[start : start + MAX_CHUNK_CHARS]
            self.chunks.append(Chunk(len(self.chunks), self.path, locator, piece, cells, values))
            cells, values = (), ()

    def flush(self) -> None:
        if self.row is not None:
            return
        text = self._take()
        if text:
            self.paragraphs += 1
            self._emit(text, f"block {self.paragraphs}")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROPPED:
            self.dropped += 1
        elif tag == "body":
            self.dropped = 0  # </head> may be left out
        elif self.dropped:
            return
        elif tag in _HEADINGS:
            self.flush()
            self.heading_level = _HEADINGS[tag]
        elif tag == "tr":
            self.flush()
            self.rows += 1
            self.row = []
        elif tag in ("td", "th"):
            self.buffer = []
        elif tag == "table":
            self.flush()
            self.tables += 1
            self.rows = 0
        elif tag in _BLOCKS:
            self.flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROPPED:
            self.dropped = max(0, self.dropped - 1)
        elif self.dropped:
            return
        elif tag in _HEADINGS and self.heading_level:
            title = self._take()
            level, self.heading_level = self.heading_level, 0
            if title:
                self.headings = [h for h in self.headings if h[0] < level] + [(level, title)]
                self._emit(title, f"heading {len(self.chunks) + 1}")
        elif tag in ("td", "th") and self.row is not None:
            self.row.append(self._take())
        elif tag == "tr" and self.row is not None:
            cells, self.row = tuple(self.row), None
            if any(cells):
                self._emit(
                    " | ".join(cells),
                    f"table {self.tables} row {self.rows}",
                    cells=cells,
                    values=tuple(cell_number(c) for c in cells),
                )
        elif tag in _BLOCKS:
            self.flush()

    def handle_data(self, data: str) -> None:
        if not self.dropped:
            self.buffer.append(data)


def _decode(content: bytes) -> str:
    # PostgreSQL text cannot hold NUL
    return content.decode("utf-8", errors="replace").replace("\x00", "")


def extract_html(content: bytes) -> list[Chunk]:
    check_size(content, "text/html")
    parser = _Extractor()
    parser.feed(_decode(content))
    parser.close()
    parser.row = None
    parser.flush()
    return parser.chunks


def extract_text(content: bytes) -> list[Chunk]:
    check_size(content, "text/plain")
    chunks: list[Chunk] = []
    for number, block in enumerate(_decode(content).split("\n\n"), 1):
        text = " ".join(block.split())
        for start in range(0, len(text), MAX_CHUNK_CHARS):
            piece = text[start : start + MAX_CHUNK_CHARS]
            chunks.append(Chunk(len(chunks), "", f"paragraph {number}", piece))
    return chunks
