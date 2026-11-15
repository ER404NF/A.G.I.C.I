from pathlib import Path

from trading_platform.data_sources.providers.fedrss.parser import parse_feed

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "fedrss"


def test_parse_feed_reads_all_items_from_the_fixture() -> None:
    xml_text = (FIXTURES / "press_monetary.xml").read_text(encoding="utf-8")
    items = parse_feed(xml_text)

    assert len(items) == 2
    first = items[0]
    assert "discount rate meetings" in first.title
    assert (
        first.link
        == "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260825a.htm"
    )
    assert first.category == "Monetary Policy"
    assert first.pub_date.year == 2026
    assert first.pub_date.month == 8
    assert first.pub_date.day == 25
    assert first.pub_date.tzinfo is not None
    assert first.pub_date.utcoffset().total_seconds() == 0
