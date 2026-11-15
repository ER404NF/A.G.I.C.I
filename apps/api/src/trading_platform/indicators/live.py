"""Live indicator values over the application socket (M6.130-M6.133, M6.202-M6.206, M6.329-M6.333).

The browser tells the server which indicator instances a chart shows (``indicator_subscribe``); the
server calculates them in this process, from the SAME M4 bars and live bar events every other
consumer sees, and pushes one small ``indicator_update`` per instance when a bar arrives or is
revised. There is no second socket and no per-indicator subscription.

Rules that keep it honest:

* **One calculation per distinct spec.** Two charts (or two tabs) that show EMA(20) of the same
  series share one ``IncrementalIndicator`` (M6.133, item 227); each gets its own message.
* **A revision of a bar that is not the newest changes later values** (every recursive value after
  it, every finite window that covers it). Sending those one by one would be a flood, so the server
  sends ONE ``indicator_invalidate`` with the time it starts from and the browser asks for that
  range again (M6.206, items 221-223).
* **Stale and duplicate revisions are ignored** (item 219). An unknown older bar, a new M4 build, or
  a client that fell too far behind gets ``indicator_resync``, never a guess (items 225, M6.330).
* **A hidden instance is released**: when nothing subscribes to a state any more it is dropped, so
  it costs nothing (item 226, M6.332).
* **The state is not the browser's**: a reconnecting browser simply subscribes again and is given
  what the server holds (item 224, M6.329); nothing is replayed.

Calculation uses the same code as the REST route (``IncrementalIndicator``), so a live value equals
the value a fresh request would return (M6.83).
"""

from __future__ import annotations

import logging
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from trading_platform.indicators.checkpoints import CheckpointStore
from trading_platform.indicators.incremental import (
    AnchorOf,
    IncrementalIndicator,
    ReconcileRequiredError,
    SeriesIdentity,
    UpdateOutcome,
)
from trading_platform.indicators.kernels import (
    CompatibilityProfile,
    IndicatorParameterError,
    IndicatorSource,
)
from trading_platform.indicators.registry import (
    ALGORITHMS,
    ProfileNotSupportedError,
    UnsupportedSeriesError,
)
from trading_platform.indicators.spec import IndicatorSpec, JsonScalar
from trading_platform.marketdata.enums import BarSettlementState, SessionKind, SessionPolicy
from trading_platform.marketdata.models import MarketBar

logger = logging.getLogger(__name__)

MAX_INSTANCES_PER_CLIENT = 40
OUTBOX_LIMIT = 500


@dataclass(frozen=True)
class LiveInstance:
    instance_id: str
    indicator_id: str
    parameters: Mapping[str, JsonScalar] = field(default_factory=dict)
    source: IndicatorSource | None = None
    compatibility_profile: CompatibilityProfile = CompatibilityProfile.PLATFORM_V1


@dataclass(frozen=True)
class LoadedBars:
    """What the loader hands over: the bars the indicators are seeded with, the known gaps, and the
    id of that exact input (the M6.2 ``input_series_build_id``)."""

    bars: Sequence[MarketBar]
    gaps: Sequence[tuple[int, int]]
    build_id: str
    # the session-day function of this market when the loader could build one (stored calendar);
    # it takes precedence over the hub's per-policy fallback
    anchors: AnchorOf | None = None


BarsLoader = Callable[
    [uuid.UUID, int, str, str, Sequence[LiveInstance]], Awaitable[LoadedBars | None]
]
# instrument, timeframe, session policy, adjustment, first and last bar start the state was seeded
# from -> the build id of those very bars as M4 holds them now (None when M4 cannot be read)
BuildProbe = Callable[[uuid.UUID, int, str, str, int, int], Awaitable[str | None]]
AnchorsFor = Callable[[str], AnchorOf | None]

SeriesKey = tuple[uuid.UUID, int, str, str]  # instrument, timeframe, session policy, adjustment


def session_allows(policy: str, kind: SessionKind) -> bool:
    """The same view the bars endpoint applies for each session policy: a live bar enters an
    indicator only if the stored bars of that view would contain it."""

    if policy == SessionPolicy.ALL_PROVIDER.value:
        return True
    allowed = {
        SessionPolicy.REGULAR_ONLY.value: {SessionKind.REGULAR, SessionKind.CONTINUOUS_24_7},
        SessionPolicy.EXTENDED.value: {
            SessionKind.REGULAR,
            SessionKind.PREMARKET,
            SessionKind.AFTERMARKET,
            SessionKind.CONTINUOUS_24_7,
        },
        SessionPolicy.CONTINUOUS.value: {SessionKind.CONTINUOUS_24_7},
        SessionPolicy.REFERENCE_DAILY.value: {SessionKind.DAILY_REFERENCE},
    }.get(policy)
    return allowed is not None and kind in allowed


@dataclass
class _Shared:
    """One running calculation, shared by every subscription to the same spec on the same series."""

    series: SeriesKey
    spec: IndicatorSpec
    indicator: IncrementalIndicator
    build_id: str
    first_bar_ns: int
    last_bar_ns: int
    calculation_revision: int = 0
    updates_computed: int = 0
    refs: dict[tuple[str, str, str], LiveInstance] = field(
        default_factory=dict
    )  # client, chart, id


@dataclass
class HubStats:
    states: int = 0
    updates: int = 0
    invalidations: int = 0
    resyncs: int = 0
    stale_ignored: int = 0
    skipped_other_session: int = 0
    overflowed: int = 0


class LiveIndicatorHub:
    def __init__(
        self,
        loader: BarsLoader,
        *,
        probe: BuildProbe | None = None,
        anchors_for: AnchorsFor | None = None,
        store: CheckpointStore | None = None,
        max_instances_per_client: int = MAX_INSTANCES_PER_CLIENT,
        outbox_limit: int = OUTBOX_LIMIT,
    ) -> None:
        self._loader = loader
        self._probe = probe
        self._anchors_for = anchors_for
        self._store = store if store is not None else CheckpointStore()
        self._max_instances = max_instances_per_client
        self._outbox_limit = outbox_limit
        self._states: dict[tuple[SeriesKey, str], _Shared] = {}
        self._outboxes: dict[str, deque[dict[str, Any]]] = {}
        self._owned: dict[str, int] = {}  # client -> number of instances it subscribes to
        self.stats = HubStats()

    # -- subscribe / unsubscribe -------------------------------------------------------------------
    async def subscribe(
        self,
        client_id: str,
        chart_id: str,
        instrument_id: uuid.UUID,
        timeframe_seconds: int,
        session_policy: str,
        instances: Sequence[LiveInstance],
        *,
        adjustment_mode: str = "RAW",
    ) -> dict[str, Any]:
        """Start (or share) the calculations of one chart. The answer says, per instance, whether it
        runs; a problem with one instance never stops the others (M6.131)."""

        series: SeriesKey = (instrument_id, timeframe_seconds, session_policy, adjustment_mode)
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        pending: list[tuple[LiveInstance, IndicatorSpec]] = []
        seen: set[str] = set()
        for instance in instances:
            problem = self._check(instance, seen, client_id)
            if problem is not None:
                rejected.append({"instance_id": instance.instance_id, "reason": problem})
                continue
            spec = self._spec(instance, timeframe_seconds, session_policy, adjustment_mode)
            if isinstance(spec, str):
                rejected.append({"instance_id": instance.instance_id, "reason": spec})
                continue
            seen.add(instance.instance_id)
            pending.append((instance, spec))
        build_id: str | None = None
        loaded: LoadedBars | None = None
        for instance, spec in pending:
            key = (series, spec.spec_hash)
            existing = self._states.get(key)
            shared: _Shared
            if existing is not None:
                shared = existing
            else:
                if loaded is None:
                    loaded = await self._loader(
                        instrument_id,
                        timeframe_seconds,
                        session_policy,
                        adjustment_mode,
                        # resolved parameters: defaults filled in, so the loader's pre-roll is right
                        [replace(i, parameters=s.parameters) for i, s in pending],
                    )
                    if loaded is None or not loaded.bars:
                        rejected.append(
                            {"instance_id": instance.instance_id, "reason": "NO_BARS_AVAILABLE"}
                        )
                        continue
                started = self._start(series, spec, loaded)
                if isinstance(started, str):
                    rejected.append({"instance_id": instance.instance_id, "reason": started})
                    continue
                shared = started
            ref = (client_id, chart_id, instance.instance_id)
            if ref not in shared.refs:
                self._owned[client_id] = self._owned.get(client_id, 0) + 1
            shared.refs[ref] = instance
            build_id = shared.build_id
            accepted.append(
                {
                    "instance_id": instance.instance_id,
                    "indicator_id": instance.indicator_id,
                    "spec_hash": spec.spec_hash,
                    "calculation_revision": shared.calculation_revision,
                }
            )
        self._outboxes.setdefault(client_id, deque())
        return {
            "type": "indicator_subscription_ack",
            "chart_id": chart_id,
            "instrument_id": str(instrument_id),
            "timeframe_seconds": timeframe_seconds,
            "market_data_build_id": build_id,
            "accepted": accepted,
            "rejected": rejected,
        }

    def unsubscribe(
        self, client_id: str, chart_id: str, instance_ids: Sequence[str] | None = None
    ) -> dict[str, Any]:
        """A hidden or removed instance stops costing anything: when nothing subscribes to a state
        it is dropped (M6.332). ``instance_ids=None`` releases the whole chart."""

        removed: list[str] = []
        for key in list(self._states):
            shared = self._states[key]
            for ref in list(shared.refs):
                client, chart, instance_id = ref
                if client != client_id or chart != chart_id:
                    continue
                if instance_ids is not None and instance_id not in instance_ids:
                    continue
                del shared.refs[ref]
                removed.append(instance_id)
                self._owned[client_id] = max(0, self._owned.get(client_id, 0) - 1)
            if not shared.refs:
                del self._states[key]
        self.stats.states = len(self._states)
        return {"type": "indicator_unsubscription_ack", "chart_id": chart_id, "removed": removed}

    def drop_client(self, client_id: str) -> None:
        """The connection ended: everything it held is released, its messages are forgotten."""

        for chart_id in {
            ref[1] for s in self._states.values() for ref in s.refs if ref[0] == client_id
        }:
            self.unsubscribe(client_id, chart_id)
        self._outboxes.pop(client_id, None)
        self._owned.pop(client_id, None)

    # -- live bars ---------------------------------------------------------------------------------
    def on_bar(self, bar: MarketBar) -> None:
        """A bar arrived or was revised (the bus calls this once per event, for every client)."""

        for (series, _), shared in list(self._states.items()):
            instrument_id, timeframe, policy, adjustment = series
            if bar.instrument_id != instrument_id or bar.timeframe_seconds != timeframe:
                continue
            if (
                not session_allows(policy, bar.session_kind)
                or bar.adjustment_mode.value != adjustment
            ):
                self.stats.skipped_other_session += 1
                continue
            self._apply(shared, bar)

    async def check_builds(self) -> int:
        """Ask M4 whether the input behind each running series has changed (a backfill or a repair
        stored different bars). Every subscriber of a changed series is told to resync and the state
        is dropped; the next subscribe seeds a new one (M6.225, M6.330). Returns how many series."""

        if self._probe is None:
            return 0
        changed = 0
        checked: dict[tuple[SeriesKey, int, int], str | None] = {}
        for (series, _), shared in list(self._states.items()):
            window = (series, shared.first_bar_ns, shared.last_bar_ns)
            if window not in checked:
                checked[window] = await self._probe(
                    *series, shared.first_bar_ns, shared.last_bar_ns
                )
            current = checked[window]
            if current is not None and current != shared.build_id:
                self._resync(shared, "BUILD_CHANGED")
                changed += 1
        return changed

    def drain(self, client_id: str, limit: int = 200) -> list[dict[str, Any]]:
        outbox = self._outboxes.get(client_id)
        if not outbox:
            return []
        out: list[dict[str, Any]] = []
        while outbox and len(out) < limit:
            out.append(outbox.popleft())
        return out

    def state_count(self) -> int:
        return len(self._states)

    def instance_count(self, client_id: str) -> int:
        return self._owned.get(client_id, 0)

    # -- internals ---------------------------------------------------------------------------------
    def _check(self, instance: LiveInstance, seen: set[str], client_id: str) -> str | None:
        if not instance.instance_id or instance.instance_id in seen:
            return "DUPLICATE_INSTANCE_ID"
        if instance.indicator_id not in ALGORITHMS:
            return "UNKNOWN_INDICATOR"
        if self._owned.get(client_id, 0) + len(seen) >= self._max_instances:
            return "TOO_MANY_INSTANCES"
        return None

    def _spec(
        self, instance: LiveInstance, timeframe: int, policy: str, adjustment: str
    ) -> IndicatorSpec | str:
        definition = ALGORITHMS[instance.indicator_id]
        try:
            spec = IndicatorSpec(
                instance.indicator_id,
                definition.version,
                instance.parameters,
                instance.source,
                timeframe,
                policy,
                adjustment,
                instance.compatibility_profile,
            )
            from trading_platform.indicators.engine import resolve_spec

            return resolve_spec(spec)
        except (IndicatorParameterError, ProfileNotSupportedError, UnsupportedSeriesError) as exc:
            return f"INVALID_PARAMETERS: {exc}"

    def _start(self, series: SeriesKey, spec: IndicatorSpec, loaded: LoadedBars) -> _Shared | str:
        definition = ALGORITHMS[spec.indicator_id]
        anchors = loaded.anchors
        if anchors is None and self._anchors_for is not None:
            anchors = self._anchors_for(series[2])
        if definition.needs_anchors and anchors is None:
            return "SESSION_ANCHORS_NOT_AVAILABLE"
        indicator = IncrementalIndicator(
            spec,
            anchors=anchors or _no_anchors,
            gaps=loaded.gaps,
            checkpoints=self._store,
            identity=SeriesIdentity(series[0], loaded.build_id),
        )
        try:
            indicator.seed(loaded.bars)
        except (UnsupportedSeriesError, ProfileNotSupportedError, IndicatorParameterError) as exc:
            return f"CANNOT_CALCULATE: {exc}"
        shared = _Shared(
            series,
            spec,
            indicator,
            loaded.build_id,
            loaded.bars[0].bar_start_ns,
            loaded.bars[-1].bar_start_ns,
        )
        self._states[(series, spec.spec_hash)] = shared
        self.stats.states = len(self._states)
        return shared

    def _apply(self, shared: _Shared, bar: MarketBar) -> None:
        indicator = shared.indicator
        try:
            if indicator.bar_count == 0 or bar.bar_start_ns > indicator.last_bar_start_ns:
                plan = indicator.append(bar)
            else:
                plan = indicator.revise(bar)
        except ReconcileRequiredError:
            self._resync(shared, "UNKNOWN_BAR")
            return
        except (UnsupportedSeriesError, IndicatorParameterError) as exc:
            logger.warning("live indicator %s stopped: %s", shared.spec.indicator_id, exc)
            self._resync(shared, "CANNOT_CALCULATE")
            return
        if plan.outcome is UpdateOutcome.IGNORED_STALE:
            self.stats.stale_ignored += 1
            return
        shared.calculation_revision += 1
        shared.updates_computed += 1
        newest = indicator.index_of(bar.bar_start_ns) == indicator.bar_count - 1
        if newest:
            self._push_update(shared, bar)
        else:
            self._push_invalidate(shared, bar.bar_start_ns)

    def _push_update(self, shared: _Shared, bar: MarketBar) -> None:
        values = shared.indicator.latest_values()
        state = (
            "PROVISIONAL"
            if bar.settlement_state is BarSettlementState.PROVISIONAL
            else bar.settlement_state.value
        )
        for (client, chart, instance_id), instance in shared.refs.items():
            self._send(
                client,
                {
                    "type": "indicator_update",
                    "chart_id": chart,
                    "instance_id": instance_id,
                    "indicator_id": instance.indicator_id,
                    "time_ns": str(bar.bar_start_ns),
                    "calculation_revision": shared.calculation_revision,
                    "bar_revision": bar.revision,
                    "values": values,
                    "warmup": all(v is None for v in values.values()),
                    "state": state,
                },
            )
            self.stats.updates += 1

    def _push_invalidate(self, shared: _Shared, from_time_ns: int) -> None:
        for (client, chart, instance_id), instance in shared.refs.items():
            self._send(
                client,
                {
                    "type": "indicator_invalidate",
                    "chart_id": chart,
                    "instance_id": instance_id,
                    "indicator_id": instance.indicator_id,
                    "from_time_ns": str(from_time_ns),
                    "calculation_revision": shared.calculation_revision,
                },
            )
            self.stats.invalidations += 1

    def _resync(self, shared: _Shared, reason: str) -> None:
        for (client, chart, instance_id), _ in shared.refs.items():
            self._send(
                client,
                {
                    "type": "indicator_resync",
                    "chart_id": chart,
                    "instance_id": instance_id,
                    "reason": reason,
                },
            )
            self._owned[client] = max(0, self._owned.get(client, 0) - 1)
            self.stats.resyncs += 1
        self._states.pop((shared.series, shared.spec.spec_hash), None)
        self.stats.states = len(self._states)

    def _send(self, client_id: str, message: dict[str, Any]) -> None:
        outbox = self._outboxes.get(client_id)
        if outbox is None:
            return
        if len(outbox) >= self._outbox_limit:
            # a browser that stopped reading: drop what it missed, tell it to fetch again (M6.330)
            outbox.clear()
            outbox.append({"type": "indicator_resync", "reason": "OUTBOX_OVERFLOW"})
            self.stats.overflowed += 1
            return
        outbox.append(message)


def _no_anchors(bars: Sequence[MarketBar]) -> Sequence[Hashable]:
    raise UnsupportedSeriesError("session anchors for this market are not available yet")
