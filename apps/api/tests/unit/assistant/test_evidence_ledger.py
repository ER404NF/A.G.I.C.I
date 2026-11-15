"""The evidence ledger and the per-tool citation extractors (M10.36-M10.38), without a database."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import pytest

from trading_platform.assistant.evidence import (
    CITE_KEY,
    Citable,
    EvidenceError,
    EvidenceLedger,
)
from trading_platform.assistant.tools import citable

T1 = datetime(2026, 5, 5, 20, 0, tzinfo=UTC)
T2 = datetime(2026, 5, 6, 9, 30, tzinfo=UTC)


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(dumps(value).encode()).hexdigest()


def ledger(**tools: Any) -> EvidenceLedger:
    return EvidenceLedger(tools)


def items_tool(body: Any) -> list[Citable]:
    return [
        Citable(
            ("items", index),
            "thing",
            item["id"],
            title=item.get("title"),
            publisher="pub",
            source_url=f"https://example.com/{item['id']}",
            locator="here",
            published_at=T1,
            first_observed_at=T2,
        )
        for index, item in enumerate(body["items"])
    ]


# ---- the ledger ---------------------------------------------------------------------------------


def test_each_citable_thing_gets_the_next_id_written_beside_it() -> None:
    book = ledger(tool=items_tool)
    body = {"items": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}], "n": 2}
    tagged = json.loads(book.tag("tool", "c1", dumps(body)))
    assert [item[CITE_KEY] for item in tagged["items"]] == ["E1", "E2"]
    assert tagged["n"] == 2 and CITE_KEY not in tagged
    assert [e.evidence_id for e in book.entries] == ["E1", "E2"]


def test_the_tag_is_the_word_the_model_is_told_to_look_for() -> None:
    assert CITE_KEY == "cite"
    out = ledger(tool=items_tool).tag("tool", "c", dumps({"items": [{"id": "a"}]}))
    assert '"cite":"E1"' in out


def test_the_ledger_remembers_what_each_id_stands_for() -> None:
    book = ledger(tool=items_tool)
    book.tag("tool", "call-7", dumps({"items": [{"id": "a", "title": "A"}]}))
    entry = book.get("E1")
    assert entry is not None
    assert (entry.tool, entry.call_id) == ("tool", "call-7")
    assert (entry.source_type, entry.source_object_id) == ("thing", "a")
    assert (entry.title, entry.publisher, entry.locator) == ("A", "pub", "here")
    assert entry.source_url == "https://example.com/a"
    assert (entry.published_at, entry.first_observed_at) == (T1, T2)


def test_the_digest_is_of_the_object_as_it_was_shown_before_the_tag() -> None:
    book = ledger(tool=items_tool)
    item = {"id": "a", "title": "A", "extra": [1, 2]}
    book.tag("tool", "c", dumps({"items": [item]}))
    entry = book.get("E1")
    assert entry is not None and entry.sha256 == digest(item)


def test_a_parents_digest_does_not_include_the_tag_of_its_child() -> None:
    def nested(body: Any) -> list[Citable]:
        return [
            Citable(("record",), "event", "event-1"),
            Citable(("record", "items", 0), "item", "item-1"),
        ]

    book = ledger(tool=nested)
    record = {"id": "r", "items": [{"id": "i"}]}
    tagged = json.loads(book.tag("tool", "c", dumps({"record": record})))
    assert tagged["record"][CITE_KEY] == "E1" and tagged["record"]["items"][0][CITE_KEY] == "E2"
    parent, child = book.get("E1"), book.get("E2")
    assert parent is not None and child is not None
    assert parent.sha256 == digest(record) and child.sha256 == digest({"id": "i"})


def test_the_same_thing_seen_again_keeps_its_first_id_even_from_another_call() -> None:
    book = ledger(tool=items_tool)
    first = json.loads(book.tag("tool", "c1", dumps({"items": [{"id": "a"}, {"id": "b"}]})))
    again = json.loads(book.tag("tool", "c2", dumps({"items": [{"id": "b"}, {"id": "c"}]})))
    assert [i[CITE_KEY] for i in first["items"]] == ["E1", "E2"]
    assert [i[CITE_KEY] for i in again["items"]] == ["E2", "E3"]
    entry = book.get("E2")
    assert entry is not None and entry.call_id == "c1"  # the first sighting is what is recorded


def test_the_same_object_id_of_a_different_kind_is_a_different_thing() -> None:
    def two_kinds(body: Any) -> list[Citable]:
        return [Citable(("a",), "kind-1", "x"), Citable(("b",), "kind-2", "x")]

    book = ledger(tool=two_kinds)
    tagged = json.loads(book.tag("tool", "c", dumps({"a": {}, "b": {}})))
    assert (tagged["a"][CITE_KEY], tagged["b"][CITE_KEY]) == ("E1", "E2")


def test_the_same_object_twice_in_one_result_shares_one_id() -> None:
    def twice(body: Any) -> list[Citable]:
        return [Citable(("a",), "k", "x"), Citable(("b",), "k", "x")]

    book = ledger(tool=twice)
    tagged = json.loads(book.tag("tool", "c", dumps({"a": {}, "b": {}})))
    assert tagged["a"][CITE_KEY] == tagged["b"][CITE_KEY] == "E1" and len(book.entries) == 1


def test_a_tool_with_no_extractor_is_left_as_it_is() -> None:
    book = ledger(tool=items_tool)
    content = '{"b": 1, "a": [1,  2]}'  # deliberately not canonical
    assert book.tag("other", "c", content) == content and book.entries == ()


def test_a_result_with_nothing_citable_is_left_as_it_is() -> None:
    book = ledger(tool=lambda body: [])
    content = '{"b": 1, "a": 2}'
    assert book.tag("tool", "c", content) == content and book.entries == ()


def test_the_tagged_result_is_canonical_ascii_json() -> None:
    book = ledger(tool=items_tool)
    title = "caf" + chr(0xE9) + " " + chr(0x202E)
    out = book.tag("tool", "c", dumps({"items": [{"id": "a", "title": title}]}))
    assert out.isascii() and "\\u00e9" in out and "\\u202e" in out
    assert out == dumps(json.loads(out))  # sorted keys, no spaces


def test_the_extractor_sees_the_result_as_parsed_and_untouched() -> None:
    seen: list[Any] = []

    def spy(body: Any) -> list[Citable]:
        seen.append(json.loads(json.dumps(body)))
        return [Citable((), "k", "x")]

    book = ledger(tool=spy)
    book.tag("tool", "c", dumps({"v": 1}))
    assert seen == [{"v": 1}]


def test_a_path_that_does_not_exist_is_a_bug_not_a_silent_skip() -> None:
    book = ledger(tool=lambda body: [Citable(("missing", 3), "k", "x")])
    with pytest.raises(EvidenceError, match="no object at"):
        book.tag("tool", "c", dumps({"v": 1}))


@pytest.mark.parametrize(
    "path", [("missing",), ("list", 5), ("number", 0), ("list", 0, "deeper"), ("name", "x")]
)
def test_every_kind_of_wrong_path_is_the_same_bug(path: tuple[str | int, ...]) -> None:
    book = ledger(tool=lambda body: [Citable(path, "k", "x")])
    body = {"list": [{}], "number": 1, "name": "text"}
    with pytest.raises(EvidenceError, match="no object at"):
        book.tag("tool", "c", dumps(body))


def test_a_result_that_cannot_be_tagged_leaves_the_ledger_as_it_was() -> None:
    def half_bad(body: Any) -> list[Citable]:
        return [Citable(("a",), "k", "x"), Citable(("v",), "k", "y")]  # the second is no object

    book = ledger(tool=half_bad)
    with pytest.raises(EvidenceError):
        book.tag("tool", "c", dumps({"a": {}, "v": 1}))
    assert book.entries == () and book.get("E1") is None  # no id the model never saw is valid
    good = EvidenceLedger({"tool": lambda body: [Citable(("a",), "k", "z")]})
    good.tag("tool", "c", dumps({"a": {}}))
    assert good.get("E1") is not None


def test_a_citable_that_is_not_an_object_is_a_bug() -> None:
    book = ledger(tool=lambda body: [Citable(("v",), "k", "x")])
    with pytest.raises(EvidenceError, match="not a mapping"):
        book.tag("tool", "c", dumps({"v": 1}))


def test_an_unknown_id_is_not_in_the_ledger_and_ledgers_do_not_share() -> None:
    one, two = ledger(tool=items_tool), ledger(tool=items_tool)
    one.tag("tool", "c", dumps({"items": [{"id": "a"}]}))
    assert one.get("E1") is not None and one.get("E2") is None and one.get("e1") is None
    assert two.get("E1") is None and two.entries == ()


# ---- withdrawing what the model can no longer see (the context budget) ------------------------


def two_calls() -> tuple[EvidenceLedger, str, str]:
    book = ledger(tool=items_tool)
    book.tag("tool", "c1", dumps({"items": [{"id": "a"}, {"id": "b"}]}))
    book.tag("tool", "c2", dumps({"items": [{"id": "b"}, {"id": "c"}]}))
    return book, "c1", "c2"


def test_withdrawing_a_call_removes_the_ids_only_that_call_carried() -> None:
    book, c1, _ = two_calls()
    assert [e.evidence_id for e in book.entries] == ["E1", "E2", "E3"]
    assert book.withdraw([c1]) == ("E1",)  # E2 (object b) is still shown by the second call
    assert [e.evidence_id for e in book.entries] == ["E2", "E3"]
    assert book.get("E1") is None and book.get("E2") is not None


def test_an_id_still_carried_by_another_result_stays_valid_until_that_goes_too() -> None:
    book, c1, c2 = two_calls()
    book.withdraw([c1])
    assert book.get("E2") is not None
    assert book.withdraw([c2]) == ("E2", "E3")
    assert book.entries == ()


def test_a_thing_shown_twice_survives_either_call_being_withdrawn_first() -> None:
    book, c1, c2 = two_calls()  # object b is in both results (E2)
    assert book.withdraw([c2]) == ("E3",)
    assert book.get("E2") is not None
    assert book.withdraw([c1]) == ("E1", "E2")


def test_withdrawing_several_calls_at_once_removes_what_only_they_carried() -> None:
    book, c1, c2 = two_calls()
    assert book.withdraw([c1, c2]) == ("E1", "E2", "E3")


def test_withdrawing_a_call_that_showed_nothing_changes_nothing() -> None:
    book, _, _ = two_calls()
    assert book.withdraw(["unknown"]) == ()
    assert book.withdraw([]) == ()
    assert len(book.entries) == 3


def test_a_withdrawn_id_is_never_given_to_something_else() -> None:
    book, c1, _ = two_calls()
    book.withdraw([c1])  # E1 gone; two ids remain
    tagged = json.loads(book.tag("tool", "c3", dumps({"items": [{"id": "d"}]})))
    assert tagged["items"][0][CITE_KEY] == "E4"  # not E3, which is taken, and not E1, which was
    assert [e.evidence_id for e in book.entries] == ["E2", "E3", "E4"]


def test_the_same_thing_seen_again_after_it_was_withdrawn_gets_a_new_id() -> None:
    book, c1, _ = two_calls()
    book.withdraw([c1])
    tagged = json.loads(book.tag("tool", "c3", dumps({"items": [{"id": "a"}]})))
    assert tagged["items"][0][CITE_KEY] == "E4"
    entry = book.get("E4")
    assert entry is not None and entry.call_id == "c3" and entry.source_object_id == "a"


def test_a_result_that_fails_half_way_does_not_count_as_showing_what_it_had_tagged() -> None:
    def tool(body: Any) -> list[Citable]:
        found = [Citable(("items", 0), "thing", "a")]
        if len(body["items"]) > 1:  # this one points at a string, which cannot carry a cite id
            found.append(Citable(("items", 1, "id"), "thing", "b"))
        return found

    book = ledger(tool=tool)
    book.tag("tool", "c1", dumps({"items": [{"id": "a"}]}))
    with pytest.raises(EvidenceError):
        book.tag("tool", "c2", dumps({"items": [{"id": "a"}, {"id": "b"}]}))
    assert [e.evidence_id for e in book.entries] == ["E1"]
    assert book.withdraw(["c1"]) == ("E1",)  # c2 never showed it: it was not tagged for the model


def test_a_result_that_cannot_be_tagged_does_not_count_as_showing_anything() -> None:
    book = ledger(tool=lambda body: [Citable(("missing",), "thing", "x")])
    with pytest.raises(EvidenceError):
        book.tag("tool", "c1", dumps({"items": []}))
    assert book.withdraw(["c1"]) == () and book.entries == ()
    ok = ledger(tool=items_tool)
    assert (
        json.loads(ok.tag("tool", "c1", dumps({"items": [{"id": "a"}]})))["items"][0][CITE_KEY]
        == "E1"
    )


# ---- the extractors -----------------------------------------------------------------------------


def only(found: list[Citable]) -> Citable:
    assert len(found) == 1
    return found[0]


def test_an_open_workspace_is_citable_and_a_closed_one_is_not() -> None:
    assert citable.active_workspace({"chart_open": False}) == []
    c = only(
        citable.active_workspace(
            {"chart_open": True, "instrument_id": "I", "timeframe_seconds": 60}
        )
    )
    assert (c.path, c.source_type, c.source_object_id) == ((), "workspace", "workspace:I:60")


def test_a_chart_snapshot_is_citable_only_when_a_chart_is_open() -> None:
    assert citable.chart_snapshot({"chart": None}) == []
    chart = {
        "instrument_id": "I",
        "timeframe_seconds": 300,
        "visible_from": "2026-01-01T00:00:00Z",
        "visible_to": "2026-01-02T00:00:00Z",
        "source": "alpaca/iex",
    }
    c = only(citable.chart_snapshot({"chart": chart}))
    assert c.path == ("chart",) and c.source_type == "chart" and c.publisher == "alpaca/iex"
    assert c.source_object_id == "chart:I:300:2026-01-01T00:00:00Z:2026-01-02T00:00:00Z"
    assert c.locator == "2026-01-01T00:00:00Z/2026-01-02T00:00:00Z"


def test_bars_are_cited_as_one_range_from_one_source() -> None:
    body = {
        "instrument_id": "I",
        "timeframe_seconds": 60,
        "from": "A",
        "to": "B",
        "source": {"provider_id": "alpaca", "feed_id": "iex", "quality": "Q"},
    }
    c = only(citable.visible_bars(body))
    assert c.path == () and c.source_type == "market_bars"
    assert c.source_object_id == "bars:I:60:A:B" and c.publisher == "alpaca/iex"
    assert c.locator == "A/B" and c.title == "60-second bars"
    assert only(citable.visible_bars({**body, "source": None})).publisher is None


def test_each_indicator_series_is_cited_with_its_settings() -> None:
    body = {
        "calculated": True,
        "from": "A",
        "to": "B",
        "indicators": [
            {"indicator_id": "macd", "parameters": {"slow": 26, "fast": 12}, "spec_hash": "h1"},
            {"indicator_id": "rsi", "parameters": {"length": 14}, "spec_hash": "h2"},
        ],
    }
    first, second = citable.indicator_values(body)
    assert first.path == ("indicators", 0) and second.path == ("indicators", 1)
    assert first.title == "MACD(fast=12, slow=26)" and second.title == "RSI(length=14)"
    assert first.source_object_id == "indicator:h1:A:B" and first.publisher
    assert first.locator == "A/B"
    assert citable.indicator_values({"calculated": False, "problems": []}) == []


def test_an_instrument_profile_is_cited_by_its_instrument() -> None:
    c = only(citable.instrument_profile({"instrument_id": "I", "symbol": "AAPL"}))
    assert (c.path, c.source_type, c.source_object_id) == ((), "instrument", "instrument:I")
    assert c.title == "AAPL" and c.publisher == "instrument master"
    assert only(citable.instrument_profile({"instrument_id": "I", "symbol": None})).title is None


def test_each_drawing_is_cited_at_the_version_that_was_shown() -> None:
    body = {
        "drawings": [
            {
                "drawing_id": "d1",
                "drawing_type": "TREND_LINE",
                "updated_at": "2026-01-02T00:00:00Z",
                "created_at": "2026-01-01T00:00:00Z",
            }
        ]
    }
    second = {**body["drawings"][0], "drawing_id": "d2"}
    c, other = citable.drawing_objects({"drawings": [*body["drawings"], second]})
    assert other.path == ("drawings", 1) and other.source_object_id.startswith("drawing:d2@")
    assert (
        c.path == ("drawings", 0)
        and c.source_type == "drawing"
        and c.publisher == "the user's chart"
    )
    assert c.source_object_id == "drawing:d1@2026-01-02T00:00:00Z"
    assert c.title == "TREND_LINE drawing" and c.first_observed_at == datetime(
        2026, 1, 1, tzinfo=UTC
    )


def reported_point(**over: Any) -> dict[str, Any]:
    point = {
        "fact_id": "f1",
        "period_end": "2026-03-31",
        "instant_date": None,
        "knowledge_start": "2026-05-05T20:00:30Z",
        "source": {"regulator": "SEC", "form": "10-Q", "accession": "0000320193-26-000010"},
    }
    return {**point, **over}


def test_each_reported_figure_is_cited_by_its_fact() -> None:
    body = {"found": True, "period": "quarterly", "metrics": {"revenue": [reported_point()]}}
    c = only(citable.fundamentals(body))
    assert c.path == ("metrics", "revenue", 0) and c.source_type == "fundamental"
    assert c.source_object_id == "fact:f1" and c.title == "revenue for 2026-03-31"
    assert c.publisher == "SEC 10-Q 0000320193-26-000010" and c.locator == "2026-03-31"
    assert c.first_observed_at == datetime(2026, 5, 5, 20, 0, 30, tzinfo=UTC)


def test_a_balance_is_cited_by_its_date_and_a_missing_source_part_is_skipped() -> None:
    point = reported_point(
        period_end=None,
        instant_date="2026-06-30",
        source={"regulator": "SEC", "form": None, "accession": None},
    )
    c = only(citable.fundamentals({"found": True, "period": "annual", "metrics": {"a": [point]}}))
    assert c.title == "a for 2026-06-30" and c.publisher == "SEC"
    bare = reported_point(source={"regulator": None, "form": None, "accession": None})
    assert (
        only(
            citable.fundamentals({"found": True, "period": "annual", "metrics": {"a": [bare]}})
        ).publisher
        is None
    )


def test_a_trailing_window_is_cited_by_its_inputs() -> None:
    window = {
        "quarter_end": "2026-03-31",
        "input_fact_ids": ["a", "b"],
        "knowledge_start": "2026-05-05T20:00:30Z",
    }
    body = {"found": True, "period": "ttm", "issuer_id": "co", "metrics": {"revenue": [window]}}
    c = only(citable.fundamentals(body))
    inputs = hashlib.sha256(b"a,b").hexdigest()[:16]
    assert c.source_type == "derived_fundamental"
    assert c.source_object_id == f"ttm:co:revenue:2026-03-31:{inputs}"
    assert c.title == "Trailing twelve months of revenue to 2026-03-31"
    assert c.publisher == "derived by the platform" and c.locator == "2026-03-31"
    other = {**window, "input_fact_ids": ["a", "c"]}
    other_body = {**body, "metrics": {"revenue": [other]}}
    assert only(citable.fundamentals(other_body)).source_object_id != c.source_object_id


def test_nothing_is_citable_when_no_company_was_found() -> None:
    assert citable.fundamentals({"found": False, "reason": "NO_ISSUER_LINKED"}) == []
    assert citable.filing_list({"found": False, "reason": "SEVERAL_ISSUERS"}) == []


def test_each_filing_is_cited_with_its_form_dates_and_document() -> None:
    filing = {
        "filing_id": "fl1",
        "form_type": "10-K",
        "filed_date": "2027-02-20",
        "source": "SEC",
        "accession": "0000320193-27-000005",
        "accepted_at": "2027-02-20T21:00:00Z",
        "knowledge_start": "2027-02-20T21:00:30Z",
        "untrusted": {"url": {"text": "https://www.sec.gov/x.htm"}},
    }
    c = only(citable.filing_list({"found": True, "filings": [filing]}))
    assert c.path == ("filings", 0) and c.source_type == "filing"
    assert c.source_object_id == "filing:fl1" and c.title == "10-K filed 2027-02-20"
    assert c.publisher == "SEC" and c.source_url == "https://www.sec.gov/x.htm"
    assert c.locator == "0000320193-27-000005"
    assert c.published_at == datetime(2027, 2, 20, 21, 0, tzinfo=UTC)
    assert c.first_observed_at == datetime(2027, 2, 20, 21, 0, 30, tzinfo=UTC)
    no_url = {**filing, "untrusted": {"url": None}, "form_type": None, "accepted_at": None}
    plain = only(citable.filing_list({"found": True, "filings": [no_url]}))
    assert plain.source_url is None and plain.title == "filing filed 2027-02-20"
    assert plain.published_at is None


def field(text: str) -> dict[str, Any]:
    return {"text": text, "truncated": False, "characters_removed": 0, "instruction_like": []}


def test_news_events_and_their_items_are_each_citable() -> None:
    item = {
        "evidence_id": "news:n1@1",
        "published_at": "2026-05-05T19:00:00Z",
        "first_observed_at": "2026-05-05T19:05:00Z",
        "untrusted": {
            "title": field("Apple reports"),
            "source_name": field("Reuters"),
            "source_url": field("https://example.com/a"),
        },
    }
    record = {
        "evidence_id": "event:e1",
        "event_type": "EARNINGS",
        "event_time": "2026-05-05T18:00:00Z",
        "first_observed_at": "2026-05-05T19:06:00Z",
        "items": [
            item,
            {
                **item,
                "evidence_id": "news:n2@1",
                "untrusted": {**item["untrusted"], "source_url": None},
            },
        ],
    }
    event, first, second = citable.news_evidence({"evidence": {"records": [record]}})
    assert (event.path, event.source_type, event.source_object_id) == (
        ("evidence", "records", 0),
        "news_event",
        "event:e1",
    )
    assert event.title == "EARNINGS"
    assert event.published_at == datetime(2026, 5, 5, 18, 0, tzinfo=UTC)
    assert event.first_observed_at == datetime(2026, 5, 5, 19, 6, tzinfo=UTC)
    assert first.first_observed_at == datetime(2026, 5, 5, 19, 5, tzinfo=UTC)
    assert first.path == ("evidence", "records", 0, "items", 0) and first.source_type == "news_item"
    assert first.source_object_id == "news:n1@1" and first.title == "Apple reports"
    assert (first.publisher, first.source_url) == ("Reuters", "https://example.com/a")
    assert first.published_at == datetime(2026, 5, 5, 19, 0, tzinfo=UTC)
    assert second.source_object_id == "news:n2@1" and second.source_url is None
    assert citable.news_evidence({"evidence": {"records": []}}) == []


def test_each_scheduled_entry_is_cited_with_its_window() -> None:
    entry = {
        "evidence_id": "schedule:s1@2",
        "window_start": "2026-06-01T12:00:00Z",
        "window_end": None,
        "recorded_at": "2026-05-01T00:00:00Z",
        "untrusted": {
            "title": field("FOMC decision"),
            "issuer_name": None,
            "source_url": field("https://example.com/fomc"),
        },
    }
    named = {
        **entry,
        "evidence_id": "schedule:s2@1",
        "untrusted": {**entry["untrusted"], "issuer_name": field("Apple Inc.")},
    }
    c, with_issuer = citable.scheduled_events({"entries": [entry, named]})
    assert with_issuer.path == ("entries", 1) and with_issuer.publisher == "Apple Inc."
    assert c.path == ("entries", 0) and c.source_type == "scheduled_event"
    assert c.source_object_id == "schedule:s1@2" and c.title == "FOMC decision"
    assert c.publisher is None and c.source_url == "https://example.com/fomc"
    assert c.locator == "2026-06-01T12:00:00Z/2026-06-01T12:00:00Z"
    ranged = {**entry, "window_end": "2026-06-01T14:00:00Z"}
    assert only(citable.scheduled_events({"entries": [ranged]})).locator == (
        "2026-06-01T12:00:00Z/2026-06-01T14:00:00Z"
    )
    assert c.first_observed_at == datetime(2026, 5, 1, tzinfo=UTC)
    assert citable.scheduled_events({"entries": []}) == []


def test_there_is_one_extractor_per_tool_of_the_registry() -> None:
    assert sorted(citable.EXTRACTORS) == [
        "get_active_workspace",
        "get_chart_snapshot",
        "get_drawing_objects",
        "get_event_sources",
        "get_filing_list",
        "get_fundamentals",
        "get_indicator_values",
        "get_instrument_profile",
        "get_news_events",
        "get_scheduled_events",
        "get_visible_bars",
    ]
