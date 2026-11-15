"""Pure reconciliation planning (M3.8.1, M3.8.2, M3.19)."""

from __future__ import annotations

from decimal import Decimal

from trading_platform.instruments.enums import (
    CandidateType,
    InstrumentType,
    LifecycleStatus,
    StatusEventType,
)
from trading_platform.instruments.reconciliation import (
    DEACTIVATE_AFTER_MISSING,
    WARNING_DELISTED_REAPPEARED,
    WARNING_DUPLICATE_KEY,
    WARNING_TICKER_REUSE,
    WARNING_UNMAPPED_VENUE,
    ExistingListing,
    StagedListing,
    listing_key,
    plan_us_listings,
)


def _listing(
    symbol: str = "AAPL",
    name: str = "Apple Inc. - Common Stock",
    mic: str | None = "XNAS",
    instrument_type: InstrumentType = InstrumentType.EQUITY_COMMON,
    record_id: str = "r1",
) -> StagedListing:
    return StagedListing(
        source_record_id=record_id,
        source_id="nasdaq_listed",
        symbol=symbol,
        name=name,
        instrument_type=instrument_type,
        mic=mic,
        test_issue=False,
        classification_source="name_rule",
        classification_confidence=Decimal("0.90"),
    )


def _existing(
    symbol: str = "AAPL",
    name: str = "Apple Inc. - Common Stock",
    mic: str = "XNAS",
    status: LifecycleStatus = LifecycleStatus.ACTIVE,
    instrument_type: InstrumentType = InstrumentType.EQUITY_COMMON,
    instrument_id: str = "i1",
    source_id: str = "nasdaq_listed",
    missing_streak: int = 0,
) -> ExistingListing:
    return ExistingListing(
        instrument_id, symbol, mic, name, instrument_type, status, source_id, missing_streak
    )


def test_new_listing_creates_instrument_and_first_seen_event() -> None:
    plan = plan_us_listings([_listing()], [])
    assert len(plan.creates) == 1
    assert plan.creates[0].match_key == "XNAS:AAPL"
    assert plan.status_events[0].event_type is StatusEventType.FIRST_SEEN
    assert plan.status_events[0].match_key == "XNAS:AAPL"
    assert not plan.candidates


def test_unchanged_listing_is_a_noop() -> None:
    plan = plan_us_listings([_listing()], [_existing()])
    assert plan.summary() == {
        "creates": 0,
        "updates": 0,
        "status_events": 0,
        "candidates": 0,
        "warnings": 0,
        "unchanged": 1,
        "missing": 0,
        "deactivations": 0,
        "reappeared": 0,
    }


def test_spelling_variants_match_the_same_instrument() -> None:
    plan = plan_us_listings(
        [_listing("BRK-B", "Berkshire Class B", "XNYS")],
        [_existing("BRK.B", "Berkshire Class B", "XNYS")],
    )
    assert not plan.creates
    assert plan.unchanged == 1


def test_same_symbol_on_a_different_venue_is_a_different_instrument() -> None:
    plan = plan_us_listings([_listing("ABC", mic="XNYS")], [_existing("ABC", mic="XNAS")])
    assert len(plan.creates) == 1


def test_name_change_updates_and_records_event_without_fabricated_time() -> None:
    plan = plan_us_listings([_listing(name="Apple Computer Inc.")], [_existing()])
    update = plan.updates[0]
    assert update.new_name == "Apple Computer Inc."
    assert plan.status_events[0].event_type is StatusEventType.NAME_CHANGED
    assert plan.status_events[0].details["old_name"] == "Apple Inc. - Common Stock"


def test_unknown_type_never_overwrites_a_known_type() -> None:
    plan = plan_us_listings([_listing(instrument_type=InstrumentType.UNKNOWN)], [_existing()])
    assert plan.unchanged == 1


def test_known_type_can_refine_an_existing_type() -> None:
    plan = plan_us_listings(
        [_listing(instrument_type=InstrumentType.ETF)],
        [_existing(instrument_type=InstrumentType.UNKNOWN)],
    )
    assert plan.updates[0].new_type is InstrumentType.ETF


def test_inactive_instrument_is_reactivated() -> None:
    plan = plan_us_listings([_listing()], [_existing(status=LifecycleStatus.INACTIVE)])
    assert plan.updates[0].reactivate
    assert plan.status_events[-1].event_type is StatusEventType.ACTIVATED


def test_delisted_match_is_flagged_never_revived() -> None:
    plan = plan_us_listings([_listing()], [_existing(status=LifecycleStatus.DELISTED)])
    assert [w.code for w in plan.warnings] == [WARNING_DELISTED_REAPPEARED]
    assert not plan.updates and not plan.creates


def test_symbol_change_is_a_candidate_never_an_automatic_merge() -> None:
    plan = plan_us_listings(
        [_listing("NEWX", "Acme Holdings Inc.")],
        [_existing("OLDX", "Acme Holdings Inc.", instrument_id="old")],
    )
    assert len(plan.creates) == 1  # a NEW uuid, not a merge
    assert not plan.updates
    candidate = plan.candidates[0]
    assert candidate.candidate_type is CandidateType.POSSIBLE_SYMBOL_CHANGE
    assert candidate.old_instrument_id == "old"
    assert candidate.evidence["auto_merge"] is False
    assert candidate.score < Decimal("1")


def test_no_candidate_when_old_symbol_is_still_listed() -> None:
    plan = plan_us_listings(
        [
            _listing("NEWX", "Acme Holdings Inc."),
            _listing("OLDX", "Acme Holdings Inc.", record_id="2"),
        ],
        [_existing("OLDX", "Acme Holdings Inc.", instrument_id="old")],
    )
    assert not plan.candidates


def test_name_similarity_on_another_venue_is_not_a_candidate() -> None:
    plan = plan_us_listings(
        [_listing("NEWX", "Acme Holdings Inc.", mic="XNYS")],
        [_existing("OLDX", "Acme Holdings Inc.", mic="XNAS")],
    )
    assert not plan.candidates


def test_unmapped_venue_is_skipped_with_warning() -> None:
    plan = plan_us_listings([_listing(mic=None)], [])
    assert not plan.creates
    assert plan.warnings[0].code == WARNING_UNMAPPED_VENUE


def test_duplicate_keys_in_one_snapshot_keep_first() -> None:
    plan = plan_us_listings([_listing("BRK.B"), _listing("BRK-B", record_id="2")], [])
    assert len(plan.creates) == 1
    assert plan.warnings[0].code == WARNING_DUPLICATE_KEY


def test_listing_key_uses_market_normalizer() -> None:
    assert listing_key("XNYS", "brk/b") == "XNYS:BRK.B"


# -- source disappearance (M3.7.4) ---------------------------------------------------------
def test_first_missing_snapshot_is_only_a_pending_observation() -> None:
    plan = plan_us_listings([_listing("KEEP")], [_existing("GONE", instrument_id="g")])
    assert [(m.instrument_id, m.consecutive, m.deactivate) for m in plan.missing] == [
        ("g", 1, False)
    ]
    assert not plan.updates  # nothing about its lifecycle changes yet


def test_second_consecutive_missing_snapshot_deactivates() -> None:
    plan = plan_us_listings(
        [_listing("KEEP")], [_existing("GONE", instrument_id="g", missing_streak=1)]
    )
    assert [(m.consecutive, m.deactivate) for m in plan.missing] == [(2, True)]
    assert DEACTIVATE_AFTER_MISSING == 2
    assert plan.summary()["deactivations"] == 1


def test_only_instruments_of_a_covered_source_can_go_missing() -> None:
    # the snapshot is nasdaq_listed; a KAP-sourced instrument is simply not covered by it
    plan = plan_us_listings(
        [_listing("KEEP")], [_existing("THYAO", mic="XIST", source_id="kap_bist_companies")]
    )
    assert plan.missing == []


def test_inactive_and_delisted_instruments_are_never_marked_missing() -> None:
    plan = plan_us_listings(
        [_listing("KEEP")],
        [
            _existing("OLD1", status=LifecycleStatus.INACTIVE, instrument_id="a"),
            _existing("OLD2", status=LifecycleStatus.DELISTED, instrument_id="b"),
        ],
    )
    assert plan.missing == []


def test_reappearing_after_a_pending_observation_is_recorded() -> None:
    plan = plan_us_listings([_listing("AAPL")], [_existing("AAPL", missing_streak=1)])
    assert plan.reappeared == ["i1"]
    assert plan.missing == []


def test_delisted_is_never_produced_by_disappearance() -> None:
    plan = plan_us_listings([_listing("KEEP")], [_existing("GONE", missing_streak=5)])
    assert not any(event.event_type is StatusEventType.DELISTED for event in plan.status_events)
    assert plan.missing[0].deactivate  # inactive, yes; delisted, never


def test_ticker_reuse_by_an_unrelated_issuer_creates_a_new_instrument() -> None:
    plan = plan_us_listings(
        [_listing("APPL", "Completely Different Holdings Inc.")],
        [
            _existing(
                "APPL", "Old Defunct Corp", status=LifecycleStatus.DELISTED, instrument_id="old"
            )
        ],
    )
    assert len(plan.creates) == 1
    assert plan.creates[0].supersedes_instrument_id == "old"  # the old UUID keeps its history
    assert [w.code for w in plan.warnings] == [WARNING_TICKER_REUSE]
    assert plan.status_events[0].details["reused_symbol_of"] == "old"
    assert not plan.updates


def test_delisted_with_the_same_name_is_still_never_revived() -> None:
    plan = plan_us_listings(
        [_listing("APPL", "Old Defunct Corp")],
        [_existing("APPL", "Old Defunct Corp", status=LifecycleStatus.DELISTED)],
    )
    assert not plan.creates and not plan.updates
    assert [w.code for w in plan.warnings] == [WARNING_DELISTED_REAPPEARED]
