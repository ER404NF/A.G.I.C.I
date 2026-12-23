"""M8.106 rows 101-103, 108, 110: filing content is untrusted."""

from __future__ import annotations

import pytest

from trading_platform.fundamentals.documents import (
    cell_number,
    extract_html,
    mime_mismatch,
    sniff_mime,
)
from trading_platform.fundamentals.sources.xbrl_instance import InstanceParseError, parse_instance
from trading_platform.fundamentals.sources.xml_safety import UnsafeXmlError, parse_xml

XXE = b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>'
EXTERNAL_DTD = b'<!DOCTYPE a SYSTEM "http://example.test/evil.dtd"><a/>'
BOMB = (
    b'<!DOCTYPE a [<!ENTITY x "xxxxxxxxxx"><!ENTITY y "&x;&x;&x;&x;&x;&x;&x;&x;&x;&x;">]><a>&y;</a>'
)


@pytest.mark.parametrize("document", [XXE, EXTERNAL_DTD, BOMB])
def test_a_dtd_or_entity_is_refused(document: bytes) -> None:  # rows 101-103
    with pytest.raises(UnsafeXmlError):
        parse_xml(document)


def test_ordinary_xml_still_parses_and_size_and_syntax_are_checked() -> None:
    assert parse_xml(b"<a><b>1</b></a>").findtext("b") == "1"
    with pytest.raises(UnsafeXmlError):
        parse_xml(b"<a>", max_bytes=100)
    with pytest.raises(UnsafeXmlError):
        parse_xml(b"<a/>" * 100, max_bytes=10)


def test_nothing_active_survives_html_extraction() -> None:  # row 108
    page = (
        b'<div onclick="steal()"><script>steal()</script><style>a{}</style>'
        b'<iframe src="http://x">inside</iframe><a href="javascript:steal()">link text</a>'
        b'<img src=x onerror="steal()"></div>'
    )
    text = " ".join(chunk.text for chunk in extract_html(page))
    assert text == "link text"


def test_a_type_that_contradicts_the_bytes_is_flagged() -> None:  # row 110
    assert sniff_mime(b"%PDF-1.7") == "application/pdf"
    assert mime_mismatch("text/html", "application/pdf")
    assert not mime_mismatch("text/xml; charset=utf-8", "application/xml")
    assert not mime_mismatch(None, "application/pdf")


def test_text_after_an_embed_or_an_unclosed_head_is_kept() -> None:
    page = b"<html><head><title>t</title><body><p>one</p><embed src=x><p>two</p></body></html>"
    assert [chunk.text for chunk in extract_html(page)] == ["one", "two"]


def test_a_nul_byte_never_reaches_the_database() -> None:
    assert [chunk.text for chunk in extract_html(b"<html><p>a\x00b</p>")] == ["ab"]


@pytest.mark.parametrize(
    ("text", "number"),
    [("(1,234.50)", "-1234.50"), ("$ 7", "7"), ("1E+30", None), ("1_000", None), ("NaN", None)],
)
def test_only_plain_digits_are_a_number(text: str, number: str | None) -> None:
    """In full, 1E+999999999 is a gigabyte of zeros."""

    assert cell_number(text) == number


def test_an_absurd_exponent_in_an_instance_is_refused() -> None:
    document = b"""<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
      xmlns:us-gaap="http://fasb.org/us-gaap/2025">
      <xbrli:context id="c"><xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period>
      </xbrli:context><xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
      <us-gaap:Assets contextRef="c" unitRef="u">1E+200</us-gaap:Assets></xbrli:xbrl>"""
    with pytest.raises(InstanceParseError, match="exponent"):
        parse_instance(document, cik="320193", accession="0000320193-26-000001")
