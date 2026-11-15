"""Per-product sequence tracking for feeds with increasing sequence numbers (M4.21).

    seq == previous + 1  -> contiguous
    seq >  previous + 1  -> GAP (record it, repair through REST, reconcile)
    seq <  previous      -> duplicate / out-of-order candidate (never applied twice)

Coinbase warns that messages can be dropped or reordered even though the transport is TCP, so a
gap is a normal, expected event, not an exception.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SequenceVerdict(StrEnum):
    FIRST = "FIRST"
    CONTIGUOUS = "CONTIGUOUS"
    GAP = "GAP"
    DUPLICATE_OR_OUT_OF_ORDER = "DUPLICATE_OR_OUT_OF_ORDER"


@dataclass(frozen=True)
class SequenceResult:
    verdict: SequenceVerdict
    product_id: str
    sequence: int
    expected: int | None = None
    missing_from: int | None = None  # first missing sequence number (GAP)
    missing_to: int | None = None  # last missing sequence number (GAP)

    @property
    def missing_count(self) -> int:
        if self.missing_from is None or self.missing_to is None:
            return 0
        return self.missing_to - self.missing_from + 1


class SequenceTracker:
    def __init__(self) -> None:
        self._last: dict[str, int] = {}

    def observe(self, product_id: str, sequence: int) -> SequenceResult:
        last = self._last.get(product_id)
        if last is None:
            self._last[product_id] = sequence
            return SequenceResult(SequenceVerdict.FIRST, product_id, sequence)
        expected = last + 1
        if sequence == expected:
            self._last[product_id] = sequence
            return SequenceResult(SequenceVerdict.CONTIGUOUS, product_id, sequence, expected)
        if sequence > expected:
            self._last[product_id] = sequence  # move on; the hole is repaired separately
            return SequenceResult(
                SequenceVerdict.GAP, product_id, sequence, expected, expected, sequence - 1
            )
        # equal to the last one = duplicate, lower = late/out-of-order: the high-water mark stays
        return SequenceResult(
            SequenceVerdict.DUPLICATE_OR_OUT_OF_ORDER, product_id, sequence, expected
        )

    def reset(self, product_id: str | None = None) -> None:
        """A reconnect starts a new sequence context (call after resubscribing)."""

        if product_id is None:
            self._last.clear()
        else:
            self._last.pop(product_id, None)
