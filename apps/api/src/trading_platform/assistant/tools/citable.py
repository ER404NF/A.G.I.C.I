"""What is citable in each tool's result (M10.36-M10.38), kept next to the tools' own shapes.

One extractor per tool. It reads the result body the tool produced and says which objects in it a
claim may cite, with the facts a citation needs (type, a stable id, a title, the publisher, the
document URL, a locator, and when it was published and first observed). Titles, publishers and URLs
are taken only from fields the tool already cleaned and fenced; an extractor never reads a model
argument and never builds a URL.

``EXTRACTORS`` must hold exactly the tools of the registry: a test fails if a tool is added without
saying what in its result is citable, or deliberately nothing.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from trading_platform.assistant.evidence import Citable, Extractor

Body = Mapping[str, Any]


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _text(untrusted_field: Mapping[str, Any] | None) -> str | None:
    """The cleaned text of a fenced field, or None."""

    return None if untrusted_field is None else str(untrusted_field["text"])


# -- chart and market data ----------------------------------------------------------------------
def active_workspace(body: Body) -> list[Citable]:
    if not body.get("chart_open"):
        return []
    return [
        Citable(
            (),
            "workspace",
            f"workspace:{body['instrument_id']}:{body['timeframe_seconds']}",
            title="The user's open chart",
        )
    ]


def chart_snapshot(body: Body) -> list[Citable]:
    chart = body.get("chart")
    if chart is None:
        return []
    return [
        Citable(
            ("chart",),
            "chart",
            f"chart:{chart['instrument_id']}:{chart['timeframe_seconds']}:"
            f"{chart['visible_from']}:{chart['visible_to']}",
            title="The user's chart",
            publisher=chart["source"],
            locator=f"{chart['visible_from']}/{chart['visible_to']}",
        )
    ]


def visible_bars(body: Body) -> list[Citable]:
    source = body["source"]
    return [
        Citable(
            (),
            "market_bars",
            f"bars:{body['instrument_id']}:{body['timeframe_seconds']}:{body['from']}:{body['to']}",
            title=f"{body['timeframe_seconds']}-second bars",
            publisher=f"{source['provider_id']}/{source['feed_id']}" if source else None,
            locator=f"{body['from']}/{body['to']}",
        )
    ]


def indicator_values(body: Body) -> list[Citable]:
    if not body.get("calculated"):
        return []
    found = []
    for index, series in enumerate(body["indicators"]):
        settings = ", ".join(f"{k}={v}" for k, v in sorted(series["parameters"].items()))
        found.append(
            Citable(
                ("indicators", index),
                "indicator",
                f"indicator:{series['spec_hash']}:{body['from']}:{body['to']}",
                title=f"{series['indicator_id'].upper()}({settings})",
                publisher="platform indicator engine",
                locator=f"{body['from']}/{body['to']}",
            )
        )
    return found


def instrument_profile(body: Body) -> list[Citable]:
    return [
        Citable(
            (),
            "instrument",
            f"instrument:{body['instrument_id']}",
            title=body["symbol"],
            publisher="instrument master",
        )
    ]


def drawing_objects(body: Body) -> list[Citable]:
    return [
        Citable(
            ("drawings", index),
            "drawing",
            f"drawing:{drawing['drawing_id']}@{drawing['updated_at']}",
            title=f"{drawing['drawing_type']} drawing",
            publisher="the user's chart",
            first_observed_at=_dt(drawing["created_at"]),
        )
        for index, drawing in enumerate(body["drawings"])
    ]


# -- fundamentals and filings -------------------------------------------------------------------
def fundamentals(body: Body) -> list[Citable]:
    if not body.get("found"):
        return []
    found = []
    for name, points in body["metrics"].items():
        for index, point in enumerate(points):
            if body["period"] == "ttm":
                inputs = hashlib.sha256(",".join(point["input_fact_ids"]).encode()).hexdigest()[:16]
                found.append(
                    Citable(
                        ("metrics", name, index),
                        "derived_fundamental",
                        f"ttm:{body['issuer_id']}:{name}:{point['quarter_end']}:{inputs}",
                        title=f"Trailing twelve months of {name} to {point['quarter_end']}",
                        publisher="derived by the platform",
                        locator=point["quarter_end"],
                        first_observed_at=_dt(point["knowledge_start"]),
                    )
                )
                continue
            source = point["source"]
            ended = point["period_end"] or point["instant_date"]
            found.append(
                Citable(
                    ("metrics", name, index),
                    "fundamental",
                    f"fact:{point['fact_id']}",
                    title=f"{name} for {ended}",
                    publisher=" ".join(
                        part
                        for part in (source["regulator"], source["form"], source["accession"])
                        if part
                    )
                    or None,
                    locator=ended,
                    first_observed_at=_dt(point["knowledge_start"]),
                )
            )
    return found


def filing_list(body: Body) -> list[Citable]:
    if not body.get("found"):
        return []
    return [
        Citable(
            ("filings", index),
            "filing",
            f"filing:{filing['filing_id']}",
            title=f"{filing['form_type'] or 'filing'} filed {filing['filed_date']}",
            publisher=filing["source"],
            source_url=_text(filing["untrusted"]["url"]),
            locator=filing["accession"],
            published_at=_dt(filing["accepted_at"]),
            first_observed_at=_dt(filing["knowledge_start"]),
        )
        for index, filing in enumerate(body["filings"])
    ]


# -- news and calendar --------------------------------------------------------------------------
def news_evidence(body: Body) -> list[Citable]:
    found = []
    for r_index, record in enumerate(body["evidence"]["records"]):
        found.append(
            Citable(
                ("evidence", "records", r_index),
                "news_event",
                record["evidence_id"],
                title=str(record["event_type"]),
                published_at=_dt(record["event_time"]),
                first_observed_at=_dt(record["first_observed_at"]),
            )
        )
        for i_index, item in enumerate(record["items"]):
            fenced = item["untrusted"]
            found.append(
                Citable(
                    ("evidence", "records", r_index, "items", i_index),
                    "news_item",
                    item["evidence_id"],
                    title=_text(fenced["title"]),
                    publisher=_text(fenced["source_name"]),
                    source_url=_text(fenced["source_url"]),
                    published_at=_dt(item["published_at"]),
                    first_observed_at=_dt(item["first_observed_at"]),
                )
            )
    return found


def scheduled_events(body: Body) -> list[Citable]:
    return [
        Citable(
            ("entries", index),
            "scheduled_event",
            entry["evidence_id"],
            title=_text(entry["untrusted"]["title"]),
            publisher=_text(entry["untrusted"]["issuer_name"]),
            source_url=_text(entry["untrusted"]["source_url"]),
            locator=f"{entry['window_start']}/{entry['window_end'] or entry['window_start']}",
            first_observed_at=_dt(entry["recorded_at"]),
        )
        for index, entry in enumerate(body["entries"])
    ]


EXTRACTORS: dict[str, Extractor] = {
    "get_active_workspace": active_workspace,
    "get_chart_snapshot": chart_snapshot,
    "get_visible_bars": visible_bars,
    "get_indicator_values": indicator_values,
    "get_instrument_profile": instrument_profile,
    "get_drawing_objects": drawing_objects,
    "get_fundamentals": fundamentals,
    "get_filing_list": filing_list,
    "get_news_events": news_evidence,
    "get_event_sources": news_evidence,
    "get_scheduled_events": scheduled_events,
}
