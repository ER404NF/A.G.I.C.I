"""M10.25/M10.30: the news tools' pure parts: source priority, fitting a result into its byte
budget, the decision time and how a calendar entry is described. (The tools against a real
database are in ``tests/integration/test_assistant_news_tools_postgres.py``.)"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from trading_platform.assistant.tools.news_tools import (
    NEWS_BYTES,
    SOURCE_ORDER_NOTE,
    decision_time,
    fit_events,
    prioritize,
    source_rank,
)
from trading_platform.assistant.tools.registry import Principal, ToolContext
from trading_platform.news.evidence import (
    EventEvidence,
    EvidencePackage,
    ItemEvidence,
    ItemUntrusted,
    UntrustedField,
)

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def field(text: str) -> UntrustedField:
    return UntrustedField(text=text, truncated=False, characters_removed=0, instruction_like=[])


def item(
    authority: str = "NEWS_PUBLISHER",
    *,
    primary: bool = False,
    minutes: int = 0,
    title: str = "A headline",
) -> ItemEvidence:
    news_id = uuid.uuid4()
    return ItemEvidence(
        evidence_id=f"news:{news_id}@1",
        news_id=news_id,
        revision_number=1,
        source_id=authority.lower(),
        authority_class=authority,
        is_official=authority.startswith("PRIMARY_"),
        is_primary=primary,
        published_at=None,
        published_at_confidence=None,
        first_observed_at=T0 + timedelta(minutes=minutes),
        correction_state="ACTIVE",
        untrusted=ItemUntrusted(
            title=field(title), summary=None, source_name=field("A source"), source_url=None
        ),
    )


def record(items: list[ItemEvidence], minutes: int = 0) -> EventEvidence:
    event_id = uuid.uuid4()
    return EventEvidence(
        evidence_id=f"event:{event_id}",
        event_id=event_id,
        event_type="LEGAL_REGULATORY",
        event_time=None,
        first_observed_at=T0 + timedelta(minutes=minutes),
        confidence="INFERRED",
        classification_rule=None,
        taxonomy_version=None,
        linked=[],
        items=items,
    )


def package(*records: EventEvidence) -> EvidencePackage:
    return EvidencePackage(as_of=T0 + timedelta(days=1), records=list(records))


def size(body: dict) -> int:  # type: ignore[type-arg]
    return len(json.dumps(body, ensure_ascii=True, sort_keys=True, separators=(",", ":")))


class TestSourceRank:
    def test_the_priority_of_m10_25(self) -> None:
        primary = item("PRIMARY_CENTRAL_BANK", primary=True)
        other_official = item("PRIMARY_REGULATOR")
        publisher = item("NEWS_PUBLISHER")
        aggregator = item("NEWS_AGGREGATOR")
        other = item("OTHER")
        assert [
            source_rank(i) for i in (primary, other_official, publisher, aggregator, other)
        ] == [
            0,
            1,
            2,
            3,
            3,
        ]

    def test_a_primary_item_that_is_not_official_is_not_ranked_as_one(self) -> None:
        assert source_rank(item("NEWS_PUBLISHER", primary=True)) == 2

    def test_every_primary_authority_class_counts_as_official(self) -> None:
        for authority in (
            "PRIMARY_REGULATOR",
            "PRIMARY_CENTRAL_BANK",
            "PRIMARY_STATISTICS",
            "PRIMARY_ISSUER",
        ):
            assert source_rank(item(authority, primary=True)) == 0
            assert source_rank(item(authority)) == 1

    def test_items_are_ordered_by_rank_then_by_when_they_were_first_seen(self) -> None:
        aggregator = item("NEWS_AGGREGATOR", minutes=1)  # seen first, ranked last
        late_publisher = item("NEWS_PUBLISHER", minutes=30)
        early_publisher = item("NEWS_PUBLISHER", minutes=10)
        official = item("PRIMARY_REGULATOR", minutes=50)
        primary = item("PRIMARY_CENTRAL_BANK", primary=True, minutes=90)
        pkg = package(record([aggregator, late_publisher, early_publisher, official, primary]))
        prioritize(pkg)
        assert pkg.records[0].items == [
            primary,
            official,
            early_publisher,
            late_publisher,
            aggregator,
        ]

    def test_items_of_one_rank_are_in_the_order_they_were_first_seen_not_in_id_order(self) -> None:
        times = [41, 7, 29, 3, 53, 17, 11, 37]  # ids are random, so only the time can sort these
        items = [item("NEWS_PUBLISHER", minutes=m) for m in times]
        pkg = package(record(items))
        prioritize(pkg)
        assert [i.first_observed_at for i in pkg.records[0].items] == sorted(
            T0 + timedelta(minutes=m) for m in times
        )

    def test_each_event_is_ordered_on_its_own(self) -> None:
        a = record([item("NEWS_AGGREGATOR"), item("NEWS_PUBLISHER")])
        b = record(
            [item("NEWS_PUBLISHER", minutes=5), item("PRIMARY_ISSUER", primary=True, minutes=9)]
        )
        pkg = package(a, b)
        prioritize(pkg)
        assert [i.authority_class for i in pkg.records[0].items] == [
            "NEWS_PUBLISHER",
            "NEWS_AGGREGATOR",
        ]
        assert [i.authority_class for i in pkg.records[1].items] == [
            "PRIMARY_ISSUER",
            "NEWS_PUBLISHER",
        ]

    def test_the_order_is_stated_to_the_model(self) -> None:
        assert "primary official source first" in SOURCE_ORDER_NOTE


class TestFitEvents:
    def test_a_result_that_fits_is_returned_whole(self) -> None:
        pkg = package(record([item()], 1), record([item()], 2))
        body = fit_events(pkg, budget=NEWS_BYTES)
        assert len(body["evidence"]["records"]) == 2
        assert body["events_omitted_older"] == 0 and body["items_omitted"] == {}
        assert body["order"] == SOURCE_ORDER_NOTE

    def test_the_oldest_events_go_first_and_are_counted(self) -> None:
        records = [record([item(title="t" * 300)], minutes) for minutes in range(10)]
        pkg = package(*records)
        whole = size(fit_events(package(*[r.model_copy(deep=True) for r in records]), budget=10**9))
        budget = whole // 2
        body = fit_events(pkg, budget=budget)
        kept = body["evidence"]["records"]
        assert size(body) <= budget
        assert 0 < len(kept) < 10
        assert body["events_omitted_older"] == 10 - len(kept)
        assert [r["evidence_id"] for r in kept] == [
            r.evidence_id for r in records[10 - len(kept) :]
        ]

    def test_exactly_at_the_budget_nothing_is_dropped(self) -> None:
        pkg = package(record([item()], 1), record([item()], 2))
        exact = size(fit_events(pkg.model_copy(deep=True), budget=10**9))
        body = fit_events(pkg, budget=exact)
        assert body["events_omitted_older"] == 0 and len(body["evidence"]["records"]) == 2
        body = fit_events(pkg.model_copy(deep=True), budget=exact - 1)
        assert body["events_omitted_older"] == 1

    def test_one_event_too_big_loses_its_lowest_priority_items_and_says_so(self) -> None:
        items = [
            item("PRIMARY_CENTRAL_BANK", primary=True, title="official " + "x" * 280),
            *[item("NEWS_AGGREGATOR", minutes=i, title="agg " + "y" * 280) for i in range(1, 8)],
        ]
        rec = record(items)
        pkg = package(rec)
        prioritize(pkg)
        evidence_id = rec.evidence_id
        whole = size(fit_events(pkg.model_copy(deep=True), budget=10**9))
        body = fit_events(pkg, budget=whole // 2)
        (kept,) = body["evidence"]["records"]
        assert size(body) <= whole // 2
        assert (
            kept["items"][0]["authority_class"] == "PRIMARY_CENTRAL_BANK"
        )  # the best source stays
        assert body["items_omitted"][evidence_id] == 8 - len(kept["items"]) > 0
        assert body["events_omitted_older"] == 0

    def test_an_empty_package_is_fine(self) -> None:
        body = fit_events(package(), budget=NEWS_BYTES)
        assert body["evidence"]["records"] == [] and body["events_omitted_older"] == 0

    def test_nothing_is_cut_inside_a_field(self) -> None:
        pkg = package(record([item(title="z" * 300)], 1), record([item(title="z" * 300)], 2))
        body = fit_events(
            pkg, budget=size(fit_events(pkg.model_copy(deep=True), budget=10**9)) - 50
        )
        for rec in body["evidence"]["records"]:
            for it in rec["items"]:
                assert it["untrusted"]["title"]["text"] == "z" * 300


class TestDecisionTime:
    def test_it_is_the_turns_moment_when_there_is_one_and_the_clock_otherwise(self) -> None:
        principal = Principal(uuid.uuid4())
        past = T0 - timedelta(days=200)
        assert decision_time(ToolContext(principal, T0, as_of=past)) == past
        assert decision_time(ToolContext(principal, T0)) == T0

    @pytest.mark.parametrize("seconds", [0, 1])
    def test_the_clock_is_used_even_when_the_moment_equals_it(self, seconds: int) -> None:
        principal = Principal(uuid.uuid4())
        moment = T0 + timedelta(seconds=seconds)
        assert decision_time(ToolContext(principal, T0, as_of=moment)) == moment
