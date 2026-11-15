"""One step at a time: the recurrences of the recursive indicators, with a state that can be saved.

Every recursive kernel (EMA, RMA, RSI, ATR, MACD, DMI/ADX, OBV, VWAP) is built from these
steppers, so the batch kernels and a run resumed from a checkpoint (M6.74-M6.76) use the SAME
arithmetic, line by line, and cannot drift apart (M6.83). A stepper takes one input at a time and
answers what the kernel would have written at that index; ``state()`` is a plain JSON value
(floats and integers, no NaN) and ``from_state`` rebuilds a stepper that continues exactly where
the saved one stopped.

Seeds. Every smoother starts from the mean of its first ``n`` inputs (M6.23, M6.28), so a state
taken before the seed is complete carries the inputs seen so far; a state taken after it carries
only the smoothed value. A checkpoint at any bar is therefore exact, not only after warm-up.
"""

from __future__ import annotations

import math
from collections.abc import Hashable
from typing import Any

State = dict[str, Any]


class CheckpointStateError(ValueError):
    """A saved state is not one this stepper wrote: it is refused, never repaired (M6.283)."""


def _need(state: State, key: str, kind: type | tuple[type, ...]) -> Any:
    value = state.get(key)
    if isinstance(value, bool) or not isinstance(value, kind):
        raise CheckpointStateError(f"checkpoint state field {key!r} is missing or malformed")
    return value


def _floats(state: State, key: str) -> list[float]:
    raw = _need(state, key, list)
    if any(
        isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) for v in raw
    ):
        raise CheckpointStateError(
            f"checkpoint state field {key!r} holds a value that is not finite"
        )
    return [float(v) for v in raw]


def _optional_float(state: State, key: str) -> float | None:
    value = state.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise CheckpointStateError(f"checkpoint state field {key!r} is not a finite number")
    return float(value)


class MeanSeededSmoother:
    """Shared by EMA (alpha = 2/(n+1)) and RMA / Wilder (alpha = 1/n): the first ``n`` inputs make
    the seed, then ``previous`` moves by the recurrence."""

    kind = "smoother"

    def __init__(self, n: int, wilder: bool) -> None:
        self.n = n
        self.wilder = wilder
        self._alpha = 2.0 / (n + 1)
        self._seed: list[float] = []
        self.previous: float | None = None

    def update(self, x: float) -> float | None:
        if self.previous is None:
            self._seed.append(x)
            if len(self._seed) < self.n:
                return None
            self.previous = math.fsum(self._seed) / self.n
            self._seed = []
            return self.previous
        if self.wilder:
            self.previous = ((self.n - 1) * self.previous + x) / self.n
        else:
            self.previous = self._alpha * x + (1.0 - self._alpha) * self.previous
        return self.previous

    def state(self) -> State:
        return {
            "n": self.n,
            "wilder": self.wilder,
            "seed": list(self._seed),
            "previous": self.previous,
        }

    @classmethod
    def from_state(cls, state: State) -> MeanSeededSmoother:
        n = _need(state, "n", int)
        wilder = state.get("wilder")
        if not isinstance(wilder, bool) or n < 1:
            raise CheckpointStateError("checkpoint state of a smoother is malformed")
        stepper = cls(n, wilder)
        stepper._seed = _floats(state, "seed")
        stepper.previous = _optional_float(state, "previous")
        if stepper.previous is not None and stepper._seed:
            raise CheckpointStateError("a smoother cannot hold both a seed and a value")
        if len(stepper._seed) >= n:
            raise CheckpointStateError("a smoother seed is longer than its length")
        return stepper


def ema_stepper(n: int) -> MeanSeededSmoother:
    return MeanSeededSmoother(n, wilder=False)


def rma_stepper(n: int) -> MeanSeededSmoother:
    return MeanSeededSmoother(n, wilder=True)


def rsi_value(avg_gain: float, avg_loss: float) -> float:
    total = avg_gain + avg_loss
    if total == 0.0:
        # PLATFORM_V1 locks this to 0 (M6.33). TA-Lib 0.8.3 returns 50 for an all-flat window;
        # M6.33's note that TA-Lib gives 0 describes an older release (see test_talib_parity.py)
        return 0.0
    return 100.0 * avg_gain / total


class RsiStepper:
    kind = "rsi"

    def __init__(self, n: int) -> None:
        self.n = n
        self._last: float | None = None
        self._gains: list[float] = []
        self._losses: list[float] = []
        self._avg_gain: float | None = None
        self._avg_loss: float | None = None

    def update(self, x: float) -> float | None:
        if self._last is None:
            self._last = x
            return None
        gain = max(x - self._last, 0.0)
        loss = max(self._last - x, 0.0)
        self._last = x
        if self._avg_gain is None or self._avg_loss is None:
            self._gains.append(gain)
            self._losses.append(loss)
            if len(self._gains) < self.n:
                return None
            self._avg_gain = math.fsum(self._gains) / self.n
            self._avg_loss = math.fsum(self._losses) / self.n
            self._gains, self._losses = [], []
        else:
            self._avg_gain = ((self.n - 1) * self._avg_gain + gain) / self.n
            self._avg_loss = ((self.n - 1) * self._avg_loss + loss) / self.n
        return rsi_value(self._avg_gain, self._avg_loss)

    def state(self) -> State:
        return {
            "n": self.n,
            "last": self._last,
            "gains": list(self._gains),
            "losses": list(self._losses),
            "avg_gain": self._avg_gain,
            "avg_loss": self._avg_loss,
        }

    @classmethod
    def from_state(cls, state: State) -> RsiStepper:
        n = _need(state, "n", int)
        if n < 1:
            raise CheckpointStateError("checkpoint state of an RSI is malformed")
        stepper = cls(n)
        stepper._last = _optional_float(state, "last")
        stepper._gains = _floats(state, "gains")
        stepper._losses = _floats(state, "losses")
        stepper._avg_gain = _optional_float(state, "avg_gain")
        stepper._avg_loss = _optional_float(state, "avg_loss")
        if (stepper._avg_gain is None) != (stepper._avg_loss is None):
            raise CheckpointStateError("an RSI state holds one average but not the other")
        if len(stepper._gains) != len(stepper._losses) or len(stepper._gains) >= n:
            raise CheckpointStateError("an RSI seed does not fit its length")
        if stepper._avg_gain is not None and stepper._gains:
            raise CheckpointStateError("an RSI cannot hold both a seed and its averages")
        return stepper


def true_range_of(high: float, low: float, previous_close: float) -> float:
    return max(high - low, abs(high - previous_close), abs(low - previous_close))


class AtrStepper:
    kind = "atr"

    def __init__(self, n: int) -> None:
        self.n = n
        self._previous_close: float | None = None
        self._smoother = rma_stepper(n)

    def update(self, high: float, low: float, close: float) -> float | None:
        if self._previous_close is None:
            self._previous_close = close
            return None  # the first bar has no true range (it has no previous close)
        tr = true_range_of(high, low, self._previous_close)
        self._previous_close = close
        return self._smoother.update(tr)

    def state(self) -> State:
        return {
            "n": self.n,
            "previous_close": self._previous_close,
            "smoother": self._smoother.state(),
        }

    @classmethod
    def from_state(cls, state: State) -> AtrStepper:
        n = _need(state, "n", int)
        stepper = cls(n)
        stepper._previous_close = _optional_float(state, "previous_close")
        stepper._smoother = MeanSeededSmoother.from_state(_need(state, "smoother", dict))
        if stepper._smoother.n != n or not stepper._smoother.wilder:
            raise CheckpointStateError("an ATR state holds a smoother of another kind")
        return stepper


class MacdStepper:
    kind = "macd"

    def __init__(self, fast: int, slow: int, signal: int) -> None:
        self.fast, self.slow, self.signal = fast, slow, signal
        self._fast = ema_stepper(fast)
        self._slow = ema_stepper(slow)
        self._signal = ema_stepper(signal)

    def update(self, x: float) -> tuple[float | None, float | None, float | None]:
        fast_value = self._fast.update(x)
        slow_value = self._slow.update(x)
        if fast_value is None or slow_value is None:
            return None, None, None
        line = fast_value - slow_value
        signal_value = self._signal.update(line)
        histogram = None if signal_value is None else line - signal_value
        return line, signal_value, histogram

    def state(self) -> State:
        return {
            "fast": self._fast.state(),
            "slow": self._slow.state(),
            "signal": self._signal.state(),
        }

    @classmethod
    def from_state(cls, state: State) -> MacdStepper:
        fast = MeanSeededSmoother.from_state(_need(state, "fast", dict))
        slow = MeanSeededSmoother.from_state(_need(state, "slow", dict))
        signal = MeanSeededSmoother.from_state(_need(state, "signal", dict))
        if fast.wilder or slow.wilder or signal.wilder:
            raise CheckpointStateError("a MACD state holds a smoother of another kind")
        stepper = cls(fast.n, slow.n, signal.n)
        stepper._fast, stepper._slow, stepper._signal = fast, slow, signal
        return stepper


class DmiStepper:
    """+DI, -DI, DX and ADX (M6.57-M6.62): Wilder smoothing of +DM, -DM and TR seeded with the mean
    of the first ``n`` changes, and ADX seeded with the mean of the first ``m`` DX values."""

    kind = "dmi"

    def __init__(self, n: int, m: int) -> None:
        self.n, self.m = n, m
        self._previous: tuple[float, float, float] | None = None  # high, low, close
        self._seed_tr: list[float] = []
        self._seed_plus: list[float] = []
        self._seed_minus: list[float] = []
        self._tr: float | None = None
        self._plus: float | None = None
        self._minus: float | None = None
        self._seed_dx: list[float] = []
        self._adx: float | None = None

    def update(
        self, high: float, low: float, close: float
    ) -> tuple[float | None, float | None, float | None, float | None]:
        if self._previous is None:
            self._previous = (high, low, close)
            return None, None, None, None
        prev_high, prev_low, prev_close = self._previous
        self._previous = (high, low, close)
        tr = true_range_of(high, low, prev_close)
        up = high - prev_high
        down = prev_low - low
        plus_dm = up if up > down and up > 0 else 0.0
        minus_dm = down if down > up and down > 0 else 0.0
        n = self.n
        if self._tr is None or self._plus is None or self._minus is None:
            self._seed_tr.append(tr)
            self._seed_plus.append(plus_dm)
            self._seed_minus.append(minus_dm)
            if len(self._seed_tr) < n:
                return None, None, None, None
            self._tr = math.fsum(self._seed_tr) / n
            self._plus = math.fsum(self._seed_plus) / n
            self._minus = math.fsum(self._seed_minus) / n
            self._seed_tr, self._seed_plus, self._seed_minus = [], [], []
        else:
            self._tr = ((n - 1) * self._tr + tr) / n
            self._plus = ((n - 1) * self._plus + plus_dm) / n
            self._minus = ((n - 1) * self._minus + minus_dm) / n
        plus_di = 0.0 if self._tr == 0.0 else 100.0 * self._plus / self._tr
        minus_di = 0.0 if self._tr == 0.0 else 100.0 * self._minus / self._tr
        total = plus_di + minus_di
        dx = 0.0 if total == 0.0 else 100.0 * abs(plus_di - minus_di) / total
        m = self.m
        if self._adx is None:
            self._seed_dx.append(dx)
            if len(self._seed_dx) == m:
                self._adx = math.fsum(self._seed_dx) / m
                self._seed_dx = []
        else:
            self._adx = ((m - 1) * self._adx + dx) / m
        return plus_di, minus_di, dx, self._adx

    def state(self) -> State:
        return {
            "n": self.n,
            "m": self.m,
            "previous": None if self._previous is None else list(self._previous),
            "seed_tr": list(self._seed_tr),
            "seed_plus": list(self._seed_plus),
            "seed_minus": list(self._seed_minus),
            "tr": self._tr,
            "plus": self._plus,
            "minus": self._minus,
            "seed_dx": list(self._seed_dx),
            "adx": self._adx,
        }

    @classmethod
    def from_state(cls, state: State) -> DmiStepper:
        n, m = _need(state, "n", int), _need(state, "m", int)
        if n < 1 or m < 1:
            raise CheckpointStateError("checkpoint state of a DMI is malformed")
        stepper = cls(n, m)
        previous = state.get("previous")
        if previous is not None:
            values = _floats(state, "previous")
            if len(values) != 3:
                raise CheckpointStateError("a DMI state holds a previous bar of the wrong size")
            stepper._previous = (values[0], values[1], values[2])
        stepper._seed_tr = _floats(state, "seed_tr")
        stepper._seed_plus = _floats(state, "seed_plus")
        stepper._seed_minus = _floats(state, "seed_minus")
        stepper._tr = _optional_float(state, "tr")
        stepper._plus = _optional_float(state, "plus")
        stepper._minus = _optional_float(state, "minus")
        stepper._seed_dx = _floats(state, "seed_dx")
        stepper._adx = _optional_float(state, "adx")
        seeds = {len(stepper._seed_tr), len(stepper._seed_plus), len(stepper._seed_minus)}
        smoothed = {stepper._tr is None, stepper._plus is None, stepper._minus is None}
        if len(seeds) != 1 or len(smoothed) != 1 or max(seeds) >= n:
            raise CheckpointStateError("a DMI state is not consistent with its length")
        if stepper._tr is not None and max(seeds) != 0:
            raise CheckpointStateError("a DMI cannot hold both a seed and its smoothed values")
        if stepper._tr is None and (stepper._seed_dx or stepper._adx is not None):
            raise CheckpointStateError("a DMI holds ADX values before its DI values exist")
        if stepper._adx is not None and stepper._seed_dx:
            raise CheckpointStateError("an ADX cannot hold both a seed and its value")
        if len(stepper._seed_dx) >= m:
            raise CheckpointStateError("an ADX seed is longer than its length")
        return stepper


class ObvStepper:
    kind = "obv"

    def __init__(self, seed_with_first_volume: bool) -> None:
        self.seed_with_first_volume = seed_with_first_volume
        self._previous_close: float | None = None
        self.total = 0.0

    def update(self, close: float, volume: float) -> float:
        if self._previous_close is None:
            self.total = volume if self.seed_with_first_volume else 0.0
        elif close > self._previous_close:
            self.total += volume
        elif close < self._previous_close:
            self.total -= volume
        self._previous_close = close
        return self.total

    def state(self) -> State:
        return {
            "seed_with_first_volume": self.seed_with_first_volume,
            "previous_close": self._previous_close,
            "total": self.total,
        }

    @classmethod
    def from_state(cls, state: State) -> ObvStepper:
        flag = state.get("seed_with_first_volume")
        if not isinstance(flag, bool):
            raise CheckpointStateError("checkpoint state of an OBV is malformed")
        stepper = cls(flag)
        stepper._previous_close = _optional_float(state, "previous_close")
        total = _optional_float(state, "total")
        if total is None:
            raise CheckpointStateError("an OBV state has no total")
        stepper.total = total
        return stepper


_NO_ANCHOR = object()


# The anchor id of a bar that precedes a custom anchor instant: it belongs to no accumulation.
BEFORE_ANCHOR = "BEFORE_ANCHOR"


class VwapStepper:
    kind = "vwap"

    def __init__(self) -> None:
        self._anchor: Hashable = _NO_ANCHOR
        self.numerator = 0.0
        self.denominator = 0.0

    def update(
        self, high: float, low: float, close: float, volume: float, anchor: Hashable
    ) -> float | None:
        if anchor != self._anchor:
            self._anchor, self.numerator, self.denominator = anchor, 0.0, 0.0
        if anchor == BEFORE_ANCHOR:
            return None  # before the anchor instant nothing is accumulated
        typical = (high + low + close) / 3.0
        self.numerator += typical * volume
        self.denominator += volume
        return self.numerator / self.denominator if self.denominator > 0 else None

    def state(self) -> State:
        anchor: Any = None if self._anchor is _NO_ANCHOR else self._anchor
        return {
            "has_anchor": self._anchor is not _NO_ANCHOR,
            "anchor": anchor,
            "numerator": self.numerator,
            "denominator": self.denominator,
        }

    @classmethod
    def from_state(cls, state: State) -> VwapStepper:
        stepper = cls()
        has = state.get("has_anchor")
        if not isinstance(has, bool):
            raise CheckpointStateError("checkpoint state of a VWAP is malformed")
        if has:
            anchor = state.get("anchor")
            if isinstance(anchor, list):
                anchor = tuple(anchor)  # a JSON array is how a tuple anchor is saved
            if not isinstance(anchor, str | int | tuple):
                raise CheckpointStateError("a VWAP state holds an anchor of an unknown kind")
            stepper._anchor = anchor
        numerator = _optional_float(state, "numerator")
        denominator = _optional_float(state, "denominator")
        if numerator is None or denominator is None or denominator < 0:
            raise CheckpointStateError("a VWAP state has no usable sums")
        stepper.numerator, stepper.denominator = numerator, denominator
        return stepper
