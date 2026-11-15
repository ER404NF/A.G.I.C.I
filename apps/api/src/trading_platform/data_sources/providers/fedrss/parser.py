"""Parse Federal Reserve RSS 2.0 feeds using the stdlib XML parser.

Confirmed live 2026-09-13 against
https://www.federalreserve.gov/feeds/press_monetary.xml.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree


@dataclass
class FedRssItem:
    title: str
    link: str
    guid: str
    description: str
    category: str | None
    pub_date: datetime


def parse_feed(xml_text: str) -> list[FedRssItem]:
    root = ElementTree.fromstring(xml_text)  # noqa: S314 - trusted, first-party source (federalreserve.gov)
    items: list[FedRssItem] = []
    for item_el in root.findall("./channel/item"):
        category_el = item_el.find("category")
        items.append(
            FedRssItem(
                title=(item_el.findtext("title") or "").strip(),
                link=(item_el.findtext("link") or "").strip(),
                guid=(item_el.findtext("guid") or "").strip(),
                description=(item_el.findtext("description") or "").strip(),
                category=category_el.text.strip()
                if category_el is not None and category_el.text
                else None,
                pub_date=parsedate_to_datetime((item_el.findtext("pubDate") or "").strip()),
            )
        )
    return items
