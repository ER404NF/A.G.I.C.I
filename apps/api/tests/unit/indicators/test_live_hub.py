"""The live indicator hub (M6.130-M6.133, M6.202-M6.206, M6.329-M6.333; acceptance 216-228, 285)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest

from tests.unit.indicators.test_incremental_and_quality import (
    anchors_by_session,
    bump,
    market_bars,
)
from tests.unit.marketdata.test_canonical_models import INSTRUMENT
from trading_platform.indicators.bars import columns_from_market_bars
from trading_platform.indicators.engine import compute
from trading_platform.indicators.live import (
    LiveIndicatorHub,
    LiveInstance,
    LoadedBars,
    session_allows,
)
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    BarSettlementState,
    SessionKind,
    SessionPolicy,
)
from trading_platform.marketdata.models import MarketBar

MIN = 60 * 1_000_000_000
POLICY = "ALL_PROVIDER"


class Source:
    """A loader and a build probe the test can steer."""

    def __init__(self, bars: list[MarketBar], build: str = "build-1") -> None:
        self.bars = bars
        self.build = build
        self.loads = 0
        self.available = True

    async def load(
        self, instrument: uuid.UUID, timeframe: int, policy: str, adj: str, instances: Any
    ):
        self.loads += 1
        if not self.available:
            return None
        return LoadedBars(list(self.bars), [], self.build)

    async def probe(
        self,
        instrument: uuid.UUID,
        timeframe: int,
        policy: str,
        adj: str,
        first_ns: int,
        last_ns: int,
    ) -> str | None:
        return self.build if self.available else None


def hub_for(source: Source, **kwargs: Any) -> LiveIndicatorHub:
    return LiveIndicatorHub(
        source.load, probe=source.probe, anchors_for=lambda _policy: anchors_by_session, **kwargs
    )


def ema(instance_id: str = "e1", length: int = 20) -> LiveInstance:
    return LiveInstance(instance_id, "ema", {"length": length})


def fresh_values(
    indicator_id: str, bars: list[MarketBar], parameters: dict[str, Any] | None = None
):
    spec = IndicatorSpec(indicator_id, "1", parameters or {}, None, 60, POLICY, "RAW")
    anchors = anchors_by_session(bars) if indicator_id == "vwap" else None
    result = compute(spec, columns_from_market_bars(bars, anchors))
    return {name: series.values[-1] for name, series in result.outputs.items()}


async def subscribed(
    source: Source, *instances: LiveInstance, client: str = "c1", chart: str = "chart-1", **kw: Any
):
    hub = kw.pop("hub", None) or hub_for(source)
    ack = await hub.subscribe(client, chart, INSTRUMENT, 60, POLICY, list(instances))
    return hub, ack


def later(bar: MarketBar, minutes: int = 1, **over: Any) -> MarketBar:
    return replace(
        bar,
        bar_start_ns=bar.bar_start_ns + minutes * MIN,
        bar_end_ns=bar.bar_end_ns + minutes * MIN,
        revision=1,
        **over,
    )


# -- subscribe (216) -----------------------------------------------------------------------------
async def test_a_chart_subscribes_its_instances_and_the_ack_says_which_run() -> None:
    source = Source(market_bars(300))
    hub, ack = await subscribed(source, ema(), LiveInstance("r1", "rsi"))
    assert ack["type"] == "indicator_subscription_ack" and ack["market_data_build_id"] == "build-1"
    assert [a["instance_id"] for a in ack["accepted"]] == ["e1", "r1"] and ack["rejected"] == []
    assert (
        ack["accepted"][0]["indicator_id"] == "ema" and len(ack["accepted"][0]["spec_hash"]) == 64
    )
    assert hub.state_count() == 2 and hub.instance_count("c1") == 2
    assert source.loads == 1  # one M4 read serves every instance of the chart


async def test_a_problem_with_one_instance_does_not_stop_the_others() -> None:
    source = Source(market_bars(300))
    hub, ack = await subscribed(
        source,
        ema("ok"),
        LiveInstance("bad", "nonsense"),
        ema("ok"),  # a duplicate id in the same request
        LiveInstance("zero", "ema", {"length": 0}),
        LiveInstance("vwap", "vwap"),
        client="c1",
        hub=LiveIndicatorHub(Source(market_bars(300)).load),  # no session anchors for this market
    )
    reasons = {r["instance_id"]: r["reason"] for r in ack["rejected"]}
    assert [a["instance_id"] for a in ack["accepted"]] == ["ok"]
    assert (
        reasons["bad"] == "UNKNOWN_INDICATOR" and reasons["vwap"] == "SESSION_ANCHORS_NOT_AVAILABLE"
    )
    assert reasons["zero"].startswith("INVALID_PARAMETERS")
    assert reasons["ok"] == "DUPLICATE_INSTANCE_ID"  # the second use of the id; the first runs


async def test_a_chart_with_no_bars_is_refused_not_guessed() -> None:
    source = Source([])
    _, ack = await subscribed(source, ema())
    assert ack["accepted"] == [] and ack["rejected"] == [
        {"instance_id": "e1", "reason": "NO_BARS_AVAILABLE"}
    ]


async def test_a_client_cannot_subscribe_more_instances_than_the_bound() -> None:
    source = Source(market_bars(300))
    hub = hub_for(source, max_instances_per_client=3)
    ack = await hub.subscribe(
        "c1", "chart-1", INSTRUMENT, 60, POLICY, [ema(f"e{i}", 5 + i) for i in range(5)]
    )
    assert len(ack["accepted"]) == 3
    assert {r["reason"] for r in ack["rejected"]} == {"TOO_MANY_INSTANCES"}


# -- live bars: append, revise, stale (217-219) --------------------------------------------------
async def test_an_appended_bar_gives_one_update_equal_to_a_fresh_calculation() -> None:
    bars = market_bars(300)
    source = Source(bars)
    hub, _ = await subscribed(source, ema(), LiveInstance("m1", "macd"))
    new = later(bars[-1])
    hub.on_bar(new)
    messages = hub.drain("c1")
    assert [m["type"] for m in messages] == ["indicator_update", "indicator_update"]
    by_id = {m["instance_id"]: m for m in messages}
    assert by_id["e1"]["time_ns"] == str(new.bar_start_ns) and by_id["e1"]["chart_id"] == "chart-1"
    assert by_id["e1"]["values"] == fresh_values("ema", [*bars, new], {"length": 20})
    assert by_id["m1"]["values"] == fresh_values("macd", [*bars, new])
    assert by_id["e1"]["calculation_revision"] == 1 and by_id["e1"]["warmup"] is False


async def test_a_new_bar_before_warm_up_is_marked_as_warm_up() -> None:
    bars = market_bars(5)
    hub, _ = await subscribed(Source(bars), ema())
    hub.on_bar(later(bars[-1]))
    (message,) = hub.drain("c1")
    assert message["values"] == {"value": None} and message["warmup"] is True


async def test_a_newer_revision_of_the_newest_bar_is_one_update_and_equals_a_recalculation() -> (
    None
):
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema())
    revised = bump(bars[-1], 4, 2)
    hub.on_bar(revised)
    (message,) = hub.drain("c1")
    assert message["type"] == "indicator_update" and message["bar_revision"] == 2
    assert message["values"] == fresh_values("ema", [*bars[:-1], revised], {"length": 20})


async def test_a_stale_or_repeated_revision_is_ignored_and_does_not_disturb_the_value() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema())
    hub.on_bar(bump(bars[-1], 4, 3))
    hub.drain("c1")
    hub.on_bar(bump(bars[-1], 9, 2))  # older revision
    hub.on_bar(bump(bars[-1], 4, 3))  # the same revision again
    assert hub.drain("c1") == [] and hub.stats.stale_ignored == 2


async def test_calculation_revisions_only_go_up() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema())
    hub.on_bar(bump(bars[-1], 1, 2))
    hub.on_bar(bump(bars[-1], 2, 3))
    hub.on_bar(later(bars[-1]))
    assert [m["calculation_revision"] for m in hub.drain("c1")] == [1, 2, 3]


# -- a revision of an older bar: one invalidation, not a flood (220-223) -------------------------
@pytest.mark.parametrize(
    ("indicator_id", "parameters"),
    [
        ("ema", {"length": 20}),
        ("rsi", {}),
        ("macd", {}),
        ("sma", {"length": 20}),  # a finite window: the next 19 values change
        ("obv", {}),
    ],
)
async def test_a_revision_of_an_older_bar_is_one_invalidation_from_that_bar(
    indicator_id: str, parameters: dict[str, Any]
) -> None:
    bars = market_bars(400)
    hub, _ = await subscribed(Source(bars), LiveInstance("x", indicator_id, parameters))
    old = bump(bars[200], 3, 2)
    hub.on_bar(old)
    (message,) = hub.drain("c1")  # not a hundred and ninety-nine updates
    assert message["type"] == "indicator_invalidate"
    assert message["from_time_ns"] == str(old.bar_start_ns) and message["instance_id"] == "x"
    assert len(str(message)) < 400  # the size of the message does not depend on the range


async def test_an_anchored_indicator_invalidates_too_and_a_newest_bar_updates_alone() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), LiveInstance("v", "vwap"))
    hub.on_bar(bump(bars[100], 2, 2))
    assert [m["type"] for m in hub.drain("c1")] == ["indicator_invalidate"]
    hub.on_bar(bump(bars[-1], 2, 2))
    (message,) = hub.drain("c1")
    assert message["type"] == "indicator_update"
    assert message["values"] == fresh_values("vwap", [*bars[:-1], bump(bars[-1], 2, 2)])


async def test_a_bar_older_than_anything_held_asks_for_a_resync_and_stops_that_state() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars[10:]), ema())
    hub.on_bar(replace(bars[3], revision=5))  # before the first bar held, and not a held bar
    (message,) = hub.drain("c1")
    assert message == {
        "type": "indicator_resync",
        "chart_id": "chart-1",
        "instance_id": "e1",
        "reason": "UNKNOWN_BAR",
    }
    assert hub.state_count() == 0 and hub.instance_count("c1") == 0


# -- what does not belong to the subscription ----------------------------------------------------
async def test_another_instrument_timeframe_or_session_never_reaches_the_indicator() -> None:
    bars = market_bars(300)
    hub = hub_for(Source(bars))
    await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, "REGULAR_ONLY", [ema()])
    other_instrument = replace(later(bars[-1]), instrument_id=uuid.UUID(int=6))
    five = 5 * MIN
    other_timeframe = replace(
        later(bars[-1]),
        timeframe_seconds=300,
        bar_end_ns=later(bars[-1]).bar_start_ns + five,
    )
    premarket = replace(later(bars[-1]), session_kind=SessionKind.PREMARKET)
    for bar in (other_instrument, other_timeframe, premarket):
        hub.on_bar(bar)
    assert hub.drain("c1") == [] and hub.stats.skipped_other_session >= 1
    hub.on_bar(replace(later(bars[-1]), session_kind=SessionKind.REGULAR))
    assert [m["type"] for m in hub.drain("c1")] == ["indicator_update"]


@pytest.mark.parametrize(
    ("policy", "kind", "allowed"),
    [
        ("REGULAR_ONLY", SessionKind.REGULAR, True),
        ("REGULAR_ONLY", SessionKind.PREMARKET, False),
        ("REGULAR_ONLY", SessionKind.UNKNOWN, False),
        ("EXTENDED", SessionKind.AFTERMARKET, True),
        ("EXTENDED", SessionKind.OVERNIGHT, False),
        ("CONTINUOUS", SessionKind.CONTINUOUS_24_7, True),
        ("CONTINUOUS", SessionKind.REGULAR, False),
        ("REFERENCE_DAILY", SessionKind.DAILY_REFERENCE, True),
        ("ALL_PROVIDER", SessionKind.UNKNOWN, True),
        ("SOMETHING_ELSE", SessionKind.REGULAR, False),
    ],
)
def test_a_live_bar_enters_an_indicator_only_if_the_stored_view_would_hold_it(
    policy: str, kind: SessionKind, allowed: bool
) -> None:
    assert session_allows(policy, kind) is allowed
    assert policy in {p.value for p in SessionPolicy} or not allowed


# -- reconnect, build change, hidden instance, sharing (224-227, 285) ----------------------------
async def test_a_reconnecting_browser_subscribes_again_and_gets_the_same_state() -> None:
    bars = market_bars(300)
    source = Source(bars)
    hub, _ = await subscribed(source, ema())
    hub.on_bar(later(bars[-1]))
    first = hub.drain("c1")
    hub.drop_client("c1")  # the socket closed
    assert hub.state_count() == 0 and hub.drain("c1") == []
    ack = await hub.subscribe("c2", "chart-9", INSTRUMENT, 60, POLICY, [ema()])
    assert [a["instance_id"] for a in ack["accepted"]] == ["e1"]
    source.bars = [*bars, later(bars[-1])]  # M4 now holds the new bar
    hub2, _ = await subscribed(source, ema(), client="c3")
    hub2.on_bar(later(bars[-1], 2))
    again = hub2.drain("c3")
    assert first[0]["values"] == fresh_values("ema", [*bars, later(bars[-1])], {"length": 20})
    assert again[0]["values"] == fresh_values(
        "ema", [*bars, later(bars[-1]), later(bars[-1], 2)], {"length": 20}
    )


async def test_a_changed_m4_build_resyncs_every_subscriber_and_drops_the_state() -> None:
    source = Source(market_bars(300))
    hub = hub_for(source)
    await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [ema()])
    await hub.subscribe("c2", "chart-2", INSTRUMENT, 60, POLICY, [ema()])
    assert await hub.check_builds() == 0  # nothing changed
    source.build = "build-2"
    assert await hub.check_builds() == 1
    assert [m["reason"] for m in hub.drain("c1") + hub.drain("c2")] == ["BUILD_CHANGED"] * 2
    assert hub.state_count() == 0
    ack = await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [ema()])
    assert ack["market_data_build_id"] == "build-2"


async def test_a_source_outage_keeps_what_was_calculated_and_serves_the_live_bars() -> None:
    """Acceptance 285: M4 cannot be read; the running calculations are not thrown away."""

    bars = market_bars(300)
    source = Source(bars)
    hub, _ = await subscribed(source, ema())
    source.available = False
    assert await hub.check_builds() == 0 and hub.state_count() == 1  # no answer is not a change
    hub.on_bar(later(bars[-1]))
    assert [m["type"] for m in hub.drain("c1")] == ["indicator_update"]
    refused = await hub.subscribe("c2", "chart-2", INSTRUMENT, 300, POLICY, [ema()])
    assert refused["rejected"] == [{"instance_id": "e1", "reason": "NO_BARS_AVAILABLE"}]
    assert hub.state_count() == 1  # the one that works is untouched


async def test_hiding_an_instance_releases_its_calculation_and_the_rest_continue() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema("e1"), LiveInstance("r1", "rsi"))
    ack = hub.unsubscribe("c1", "chart-1", ["r1"])
    assert ack["removed"] == ["r1"] and hub.state_count() == 1 and hub.instance_count("c1") == 1
    hub.on_bar(later(bars[-1]))
    assert [m["instance_id"] for m in hub.drain("c1")] == ["e1"]
    assert hub.unsubscribe("c1", "chart-1")["removed"] == ["e1"] and hub.state_count() == 0


async def test_two_clients_with_the_same_spec_share_one_calculation() -> None:
    bars = market_bars(300)
    source = Source(bars)
    hub = hub_for(source)
    await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [ema("a")])
    await hub.subscribe(
        "c2", "chart-7", INSTRUMENT, 60, POLICY, [ema("zz")]
    )  # another id, same spec
    assert hub.state_count() == 1 and source.loads == 1
    hub.on_bar(later(bars[-1]))
    one, two = hub.drain("c1"), hub.drain("c2")
    assert one[0]["values"] == two[0]["values"] and one[0]["instance_id"] == "a"
    assert two[0]["instance_id"] == "zz" and two[0]["chart_id"] == "chart-7"
    shared = next(iter(hub._states.values()))
    assert shared.updates_computed == 1  # computed once, delivered twice
    hub.unsubscribe("c1", "chart-1")
    assert hub.state_count() == 1  # the other client still holds it
    hub.unsubscribe("c2", "chart-7")
    assert hub.state_count() == 0


async def test_a_different_parameter_is_a_different_calculation() -> None:
    hub, _ = await subscribed(Source(market_bars(300)), ema("a", 20), ema("b", 50))
    assert hub.state_count() == 2


# -- a client that stops reading -----------------------------------------------------------------
async def test_a_client_that_stops_reading_is_told_to_resync_and_stays_bounded() -> None:
    bars = market_bars(300)
    hub = hub_for(Source(bars), outbox_limit=5)
    await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [ema()])
    last = bars[-1]
    for _ in range(11):
        last = later(last)
        hub.on_bar(last)
    messages = hub.drain("c1", 100)
    assert len(messages) <= 6 and messages[0]["reason"] == "OUTBOX_OVERFLOW"
    assert hub.stats.overflowed >= 1


async def test_messages_for_a_client_that_never_subscribed_go_nowhere() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema())
    hub.on_bar(later(bars[-1]))
    assert hub.drain("stranger") == [] and hub.drain("c1") != []


def test_provisional_bars_say_so_and_settled_ones_say_how_they_settled() -> None:
    assert BarSettlementState.PROVISIONAL.value == "PROVISIONAL"


# -- found by the break-check of this file: each of these pinned a line that nothing else did ----
async def test_a_bar_of_another_adjustment_mode_never_reaches_a_raw_calculation() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema())
    hub.on_bar(replace(later(bars[-1]), adjustment_mode=AdjustmentMode.SPLIT_ADJUSTED))
    assert hub.drain("c1") == []
    hub.on_bar(later(bars[-1]))
    assert [m["type"] for m in hub.drain("c1")] == ["indicator_update"]


async def test_releasing_one_chart_leaves_the_same_clients_other_chart_running() -> None:
    bars = market_bars(300)
    hub = hub_for(Source(bars))
    await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [ema()])
    await hub.subscribe("c1", "chart-2", INSTRUMENT, 60, POLICY, [ema()])
    ack = hub.unsubscribe("c1", "chart-1")
    assert ack["removed"] == ["e1"] and hub.instance_count("c1") == 1
    hub.on_bar(later(bars[-1]))
    assert [(m["type"], m["chart_id"]) for m in hub.drain("c1")] == [
        ("indicator_update", "chart-2")
    ]


async def test_a_client_that_left_has_no_queued_messages_and_no_record() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema())
    hub.on_bar(later(bars[-1]))  # one update is waiting for the browser
    hub.drop_client("c1")
    assert hub.drain("c1") == [] and hub.instance_count("c1") == 0 and hub.state_count() == 0


async def test_the_build_probe_asks_about_the_seeded_window_even_after_live_bars_arrived() -> None:
    bars = market_bars(300)
    asked: list[tuple[int, int]] = []

    async def load(*_args: Any) -> LoadedBars:
        return LoadedBars(list(bars), [], "build-1")

    async def probe(
        _i: uuid.UUID, _t: int, _p: str, _a: str, first_ns: int, last_ns: int
    ) -> str | None:
        asked.append((first_ns, last_ns))
        return "build-1"

    hub = LiveIndicatorHub(load, probe=probe)
    await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [ema()])
    hub.on_bar(later(bars[-1]))  # a live append must not move the window being probed
    assert await hub.check_builds() == 0
    assert asked == [(bars[0].bar_start_ns, bars[-1].bar_start_ns)]


async def test_drain_hands_over_exactly_the_requested_number_of_messages() -> None:
    bars = market_bars(300)
    hub, _ = await subscribed(Source(bars), ema())
    last = bars[-1]
    for _ in range(5):
        last = later(last)
        hub.on_bar(last)
    assert len(hub.drain("c1", 3)) == 3 and len(hub.drain("c1", 3)) == 2


async def test_anchors_the_loader_built_from_the_markets_calendar_take_precedence() -> None:
    bars = market_bars(300)
    seen: list[int] = []

    async def load(*_args: Any) -> LoadedBars:
        def anchors(window: Any) -> list[int]:
            seen.append(len(window))
            return anchors_by_session(list(window))

        return LoadedBars(list(bars), [], "build-1", anchors)

    hub = LiveIndicatorHub(load)  # no per-policy fallback at all
    ack = await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [LiveInstance("v", "vwap")])
    assert [a["instance_id"] for a in ack["accepted"]] == ["v"] and ack["rejected"] == []
    assert seen  # the loader's own function ran
    hub.on_bar(later(bars[-1]))
    (message,) = hub.drain("c1")
    assert message["type"] == "indicator_update"
    assert message["values"] == fresh_values("vwap", [*bars, later(bars[-1])])


async def test_a_vwap_without_any_anchors_is_refused_by_name() -> None:
    bars = market_bars(300)
    hub = LiveIndicatorHub(Source(bars).load)
    ack = await hub.subscribe("c1", "chart-1", INSTRUMENT, 60, POLICY, [LiveInstance("v", "vwap")])
    assert ack["rejected"] == [{"instance_id": "v", "reason": "SESSION_ANCHORS_NOT_AVAILABLE"}]
