"""Reading RSS, Atom and RDF feeds safely (M9.4, M9.37, M9.40; M8.92 XML rules)."""

# ruff: noqa: E501  (inline XML fixtures keep the real feeds' long lines)

from __future__ import annotations

import pytest

from trading_platform.news.feeds import (
    MAX_FEED_BYTES,
    FeedParseError,
    parse_feed,
)

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Press Releases</title>
    <language>en-us</language>
    <item>
      <title>Federal Reserve issues FOMC statement</title>
      <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20260918a.htm</link>
      <guid>https://www.federalreserve.gov/newsevents/pressreleases/monetary20260918a.htm</guid>
      <description>&lt;p&gt;The Committee decided to &lt;b&gt;maintain&lt;/b&gt; the target range.&lt;/p&gt;</description>
      <pubDate>Fri, 18 Sep 2026 18:00:00 GMT</pubDate>
    </item>
    <item>
      <title>Speech by Governor Example</title>
      <link>https://www.federalreserve.gov/newsevents/speech/example20260917a.htm</link>
      <pubDate>Thu, 17 Sep 2026 14:30:00 GMT</pubDate>
    </item>
    <item>
      <description>An entry with no title at all</description>
    </item>
  </channel>
</rss>
"""

ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="en">
  <title>Latest Filings</title>
  <entry>
    <title>8-K - CONTOSO LTD (0000789019) (Filer)</title>
    <link rel="alternate" type="text/html"
          href="https://www.sec.gov/Archives/edgar/data/789019/000078901926000006/0000789019-26-000006-index.htm"/>
    <summary>&lt;b&gt;Filed:&lt;/b&gt; 2026-06-10 &lt;b&gt;AccNo:&lt;/b&gt; 0000789019-26-000006</summary>
    <updated>2026-06-10T09:30:00-04:00</updated>
    <id>urn:tag:sec.gov,2008:accession-number=0000789019-26-000006</id>
  </entry>
  <entry>
    <title>10-Q - FABRIKAM INC (0001111111) (Filer)</title>
    <link rel="self" href="https://www.sec.gov/self"/>
    <link href="https://www.sec.gov/Archives/edgar/data/1111111/x-index.htm"/>
    <published>2026-06-10T08:00:00Z</published>
    <updated>2026-06-10T08:05:00Z</updated>
    <id>urn:tag:sec.gov,2008:accession-number=0001111111-26-000001</id>
  </entry>
</feed>
"""

RDF = b"""<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://purl.org/rss/1.0/"
         xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel rdf:about="https://www.ecb.europa.eu/rss/press.html">
    <title>ECB press releases</title>
    <dc:language>en</dc:language>
  </channel>
  <item rdf:about="https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp260918~abc.en.html">
    <title>Monetary policy decisions</title>
    <link>https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp260918~abc.en.html</link>
    <description>The Governing Council today decided...</description>
    <dc:date>2026-09-18T12:45:00+02:00</dc:date>
  </item>
</rdf:RDF>
"""


def test_an_rss_feed_becomes_items_with_the_publishers_own_strings() -> None:
    feed = parse_feed(RSS)
    assert (feed.kind, feed.title, feed.language) == ("RSS", "Press Releases", "en-us")
    assert (
        len(feed.items) == 2 and feed.skipped == 1
    )  # the title-less entry is counted, not invented
    first = feed.items[0]
    assert first.title == "Federal Reserve issues FOMC statement"
    assert first.source_item_id == first.url  # the publisher's guid, as given
    assert first.published_at == "Fri, 18 Sep 2026 18:00:00 GMT"  # text, not yet normalized
    assert first.language == "en-us"
    assert first.summary == "The Committee decided to maintain the target range."  # markup removed
    assert feed.items[1].source_item_id is None  # no guid: the item has no id of its own


def test_an_atom_feed_picks_the_alternate_link_and_keeps_both_times() -> None:
    feed = parse_feed(ATOM)
    assert (feed.kind, feed.language) == ("ATOM", "en")
    first, second = feed.items
    assert first.url == (
        "https://www.sec.gov/Archives/edgar/data/789019/000078901926000006/"
        "0000789019-26-000006-index.htm"
    )
    assert first.source_item_id == "urn:tag:sec.gov,2008:accession-number=0000789019-26-000006"
    assert first.published_at == "2026-06-10T09:30:00-04:00"  # updated stands in; no published
    assert first.source_updated_at == "2026-06-10T09:30:00-04:00"
    assert "Filed: 2026-06-10" in (first.summary or "")
    # no alternate link: the first link that has an href, but never a rel=self feed link as the item
    assert second.url == "https://www.sec.gov/Archives/edgar/data/1111111/x-index.htm"
    assert (second.published_at, second.source_updated_at) == (
        "2026-06-10T08:00:00Z",
        "2026-06-10T08:05:00Z",
    )


def test_an_rdf_feed_reads_the_central_bank_shape() -> None:
    feed = parse_feed(RDF)
    assert (feed.kind, feed.title, feed.language) == ("RDF", "ECB press releases", "en")
    (item,) = feed.items
    assert item.title == "Monetary policy decisions"
    assert item.source_item_id == item.url  # rdf:about is the item's identity
    assert item.published_at == "2026-09-18T12:45:00+02:00"
    assert item.summary == "The Governing Council today decided..."


def test_a_long_summary_is_a_snippet_not_an_article() -> None:
    body = "word " * 1000
    feed = parse_feed(
        f"<rss><channel><item><title>T</title><description>{body}</description></item></channel></rss>".encode(),
        summary_chars=100,
    )
    summary = feed.items[0].summary
    assert summary is not None and len(summary) <= 100 and summary.endswith("…")


def test_an_empty_feed_is_valid_and_has_no_items() -> None:
    feed = parse_feed(b"<rss><channel><title>Quiet</title></channel></rss>")
    assert feed.items == () and feed.skipped == 0  # a quiet feed is not a broken one


# -- refusals ----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("content", "why"),
    [
        (b"<!DOCTYPE html><html><body>Access denied</body></html>", "web page"),
        (b"<html><head></head><body>Just a moment...</body></html>", "web page"),
        (b"this is not xml at all", "well-formed"),
        (b"<rss><channel><item></channel></rss>", "well-formed"),
        (b"<root><item><title>x</title></item></root>", "not an RSS, Atom or RDF"),
        (b"<rss></rss>", "no channel"),
    ],
)
def test_what_is_not_a_feed_is_refused_with_a_reason(content: bytes, why: str) -> None:
    with pytest.raises(FeedParseError, match=why):
        parse_feed(content)


def test_a_feed_that_declares_entities_is_refused() -> None:
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>
<rss><channel><item><title>&lol2;</title></item></channel></rss>"""
    with pytest.raises(FeedParseError, match="entities"):
        parse_feed(bomb)
    external = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<rss><channel><item><title>&xxe;</title></item></channel></rss>"""
    with pytest.raises(FeedParseError, match="entities"):
        parse_feed(external)


def test_an_oversized_feed_is_refused_before_it_is_parsed() -> None:
    with pytest.raises(FeedParseError, match="size limit"):
        parse_feed(b"<rss>" + b"x" * MAX_FEED_BYTES + b"</rss>")


def test_one_bad_entry_does_not_cost_the_rest() -> None:
    feed = parse_feed(
        b"<rss><channel>"
        b"<item><title>   </title></item>"
        b"<item><title>Good one</title><guid>g1</guid></item>"
        b"<item><link>https://x.example/only-a-link</link></item>"
        b"</channel></rss>"
    )
    assert [i.title for i in feed.items] == ["Good one"] and feed.skipped == 2


# -- character references the XML parser leaves as text -----------------------------------------
def _item_with(title: str, description: str) -> bytes:
    return (
        b'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>t</title>'
        b"<item><title>"
        + title.encode()
        + b"</title><description>"
        + description.encode()
        + b"</description></item></channel></rss>"
    )


def test_a_summary_the_feed_escaped_twice_reads_as_the_text_it_means() -> None:
    # the real Federal Reserve shape: the description is CDATA that still holds "&#39;"
    raw = (
        b'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title><item>'
        b"<title>Minutes of the Board's meetings</title>"
        b"<description><![CDATA[Minutes of the Board&#39;s discount rate meetings &amp; more]]>"
        b"</description></item></channel></rss>"
    )
    (item,) = parse_feed(raw).items
    assert item.summary == "Minutes of the Board's discount rate meetings & more"


def test_a_title_the_feed_escaped_twice_is_decoded_too_and_a_clean_one_is_untouched() -> None:
    raw = (
        b'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
        b"<item><title><![CDATA[Fed&#39;s decision]]></title></item>"
        b"<item><title>AT&amp;T reports</title></item>"
        b"<item><title>Plain headline</title></item></channel></rss>"
    )
    titles = [i.title for i in parse_feed(raw).items]
    assert titles == ["Fed's decision", "AT&T reports", "Plain headline"]


def test_escaped_markup_is_still_removed_and_text_that_only_looks_like_a_tag_is_kept() -> None:
    (item,) = parse_feed(
        _item_with("t", "&lt;p&gt;Rates &lt;b&gt;held&lt;/b&gt; at 5 &lt; 6 and 7 &gt; 4&lt;/p&gt;")
    ).items
    assert item.summary == "Rates held at 5 < 6 and 7 > 4"


def test_markup_that_was_escaped_twice_does_not_come_out_as_tags() -> None:
    (item,) = parse_feed(
        _item_with("t", "<![CDATA[&lt;script&gt;alert(1)&lt;/script&gt;Hello]]>")
    ).items
    assert item.summary is not None and "<" not in item.summary and "script" not in item.summary
    assert item.summary.endswith("Hello")
