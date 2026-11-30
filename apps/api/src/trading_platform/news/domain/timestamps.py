"""Timestamp normalization for news and events (M9.13).

A publisher's timestamp is a claim, and often a sloppy one: no zone, a local zone that is only
implied, a zone abbreviation that means two different things. This module turns the text into a
UTC moment WHEN THE TEXT SAYS ENOUGH TO DO SO, and otherwise says plainly that it cannot:

* an explicit offset (``Z``, ``+0300``, an RFC 822 zone such as ``GMT`` or ``EST``) is exact
* no offset, but the source's configuration declares its zone (KAP publishes Turkey local time):
  converted, and marked as declared, not read from the text
* no offset and no declared zone: ``utc`` is None. Nothing is assumed (M9.13: "do not silently
  assume UTC"). Point-in-time work never needed it: availability is the first observation (M9.14)
* unparseable: ``utc`` is None, the original text is kept untouched

Every result keeps the original string, the declared zone, a confidence and the parser version, so a
later parser can be run over the same inputs and the difference audited. Nothing here reads a clock:
the observation time, when given, is only used to flag a timestamp from the future.
"""

from __future__ import annotations

import importlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_tz
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PARSER_VERSION = "news-time-1"

EARLIEST_PLAUSIBLE = datetime(1990, 1, 1, tzinfo=UTC)
# A publisher's clock may run a little ahead of ours; more than this is flagged, not trusted.
FUTURE_TOLERANCE = timedelta(minutes=5)

# The zone names RFC 822 section 5.1 defines, plus the military "Z" that feeds use for UTC. Any
# other alphabetic zone ("TRT", "CEST") has no agreed meaning, so it is not read.
_RFC822_ZONE_NAMES = frozenset(
    {"UT", "UTC", "GMT", "Z", "AST", "ADT", "EST", "EDT", "CST", "CDT", "MST", "MDT", "PST", "PDT"}
)
# The text's last token, when it is a zone: a signed four-digit offset (also glued to the seconds)
# or a word. A time of day ends in digits and never matches.
_TRAILING_ZONE = re.compile(r"(?:(?<=\d)|\s)([+-]\d{4}|[A-Za-z]+)\s*$")

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ONE_MICROSECOND = timedelta(microseconds=1)

# ADR-0090 (a pilot): a Rust port answers the shapes it handles and steps aside for the rest. It is
# chosen only by AGICI_TIMESTAMPS_IMPL=rust; the pure-Python code in this module is the default and
# remains the reference the port is held to.
_IMPL_VARIABLE = "AGICI_TIMESTAMPS_IMPL"


def _load_native() -> Callable[..., Any] | None:
    choice = os.environ.get(_IMPL_VARIABLE, "python").strip().lower()
    if choice == "python":
        return None
    if choice != "rust":
        raise ValueError(f"{_IMPL_VARIABLE} must be 'python' or 'rust', not {choice!r}")
    # An explicit opt-in: a missing extension is an error here, never a silent fall back to Python.
    native: Callable[..., Any] = importlib.import_module("agici_native").normalize_timestamp
    return native


_native_normalize = _load_native()


class TimeConfidence(StrEnum):
    EXPLICIT_OFFSET = "EXPLICIT_OFFSET"  # the text carries its own offset
    DECLARED_ZONE = "DECLARED_ZONE"  # the source's configured zone, applied to a bare local time
    UNKNOWN_ZONE = "UNKNOWN_ZONE"  # a local time with no zone anywhere: no UTC value is produced
    UNPARSEABLE = "UNPARSEABLE"


@dataclass(frozen=True)
class NormalizedTimestamp:
    utc: datetime | None
    original: str
    declared_timezone: str | None
    confidence: TimeConfidence
    parser_version: str = PARSER_VERSION
    flags: tuple[str, ...] = ()


def _zone(name: str | None) -> ZoneInfo | None:
    if name is None:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        # a typo in a source's configuration is a bug to fix, not a data problem to absorb
        raise ValueError(f"unknown time zone {name!r}") from exc


def _parse_iso(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _parse_rfc822(text: str) -> tuple[datetime | None, bool]:
    """(naive-or-aware datetime, whether the text gave a zone). ``-0000`` means the time is UTC and
    the writer's own zone is unknown, which is still a statement of UTC.

    Whether the text GAVE a zone is read from the text: ``parsedate_tz`` reports offset 0, not None,
    for a text with no zone and for a zone name it does not know, which would make both look like an
    explicit UTC. A zone word that is not an RFC 822 name is not read at all (None: unparseable)."""

    parsed = parsedate_tz(text)
    if parsed is None:
        return None, False
    *fields, offset = parsed
    try:
        naive = datetime(*fields[:6])  # type: ignore[arg-type,misc]
    except ValueError:
        return None, False
    zone = _TRAILING_ZONE.search(text.strip())
    if zone is None:
        return naive, False
    token = zone.group(1)
    if token[0] not in "+-" and token.upper() not in _RFC822_ZONE_NAMES:
        return None, False
    offset = offset or 0
    return naive.replace(tzinfo=UTC) - timedelta(seconds=offset), True


def _local_to_utc(naive: datetime, zone: ZoneInfo) -> tuple[datetime, tuple[str, ...]]:
    """A wall-clock time in ``zone``, with the daylight-saving oddities named, not hidden."""

    flags: list[str] = []
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    if first.utcoffset() != second.utcoffset():
        # the clock showed this time twice (autumn) or never (spring)
        round_trip = first.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
        flags.append("NONEXISTENT_LOCAL_TIME" if round_trip != naive else "AMBIGUOUS_LOCAL_TIME")
    return first.astimezone(UTC), tuple(flags)


def normalize_timestamp(
    text: str | None,
    *,
    declared_timezone: str | None = None,
    observed_at: datetime | None = None,
) -> NormalizedTimestamp:
    """Normalize one publisher timestamp. ``declared_timezone`` is the SOURCE's configured zone
    (an IANA name), applied only when the text itself has none.

    A text whose UTC instant falls outside the years 1-9999 a datetime can hold (a sentinel such as
    ``9999-12-31T23:59:59`` does, once a zone is applied) is UNPARSEABLE with an ``OUT_OF_RANGE``
    flag, never an ``OverflowError`` that would take the whole feed item down with it.

    With ``AGICI_TIMESTAMPS_IMPL=rust`` the Rust port (ADR-0090) answers the shapes it handles and
    the reference implementation below answers all the others; the result is the same either way."""

    if _native_normalize is not None:
        hit = native_answer(_native_normalize, text, declared_timezone, observed_at)
        if hit is not None:
            return hit
    return normalize_timestamp_reference(
        text, declared_timezone=declared_timezone, observed_at=observed_at
    )


def native_answer(
    native: Callable[..., Any],
    text: str | None,
    declared_timezone: str | None,
    observed_at: datetime | None,
) -> NormalizedTimestamp | None:
    """The Rust port's answer for one call, or None when it steps aside and the reference decides.
    Public so the differential tests can drive the extension without the environment switch."""

    if text is None or (observed_at is not None and observed_at.tzinfo is None):
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    _zone(declared_timezone)  # an unknown configured zone raises here, exactly as in the reference
    observed_micros = None if observed_at is None else (observed_at - _EPOCH) // _ONE_MICROSECOND
    hit = native(cleaned, declared_timezone, observed_micros)
    if hit is None:
        return None
    utc_micros, confidence, flags = hit
    utc = None if utc_micros is None else _EPOCH + timedelta(microseconds=utc_micros)
    return NormalizedTimestamp(
        utc, text, declared_timezone, TimeConfidence(confidence), flags=tuple(flags)
    )


def normalize_timestamp_reference(
    text: str | None,
    *,
    declared_timezone: str | None = None,
    observed_at: datetime | None = None,
) -> NormalizedTimestamp:
    """The pure-Python implementation: the default, and the reference the Rust port is held to."""

    try:
        return _normalize(text, declared_timezone=declared_timezone, observed_at=observed_at)
    except OverflowError:
        original = "" if text is None else text
        return NormalizedTimestamp(
            None,
            original,
            declared_timezone,
            TimeConfidence.UNPARSEABLE,
            flags=("UNPARSEABLE", "OUT_OF_RANGE"),
        )


def _normalize(
    text: str | None,
    *,
    declared_timezone: str | None,
    observed_at: datetime | None,
) -> NormalizedTimestamp:
    zone = _zone(declared_timezone)
    original = "" if text is None else text
    cleaned = original.strip()
    if not cleaned:
        return NormalizedTimestamp(None, original, declared_timezone, TimeConfidence.UNPARSEABLE)

    flags: list[str] = []
    moment = _parse_iso(cleaned)
    has_zone = moment is not None and moment.tzinfo is not None
    if moment is None:
        moment, has_zone = _parse_rfc822(cleaned)
    if moment is None:
        return NormalizedTimestamp(
            None, original, declared_timezone, TimeConfidence.UNPARSEABLE, flags=("UNPARSEABLE",)
        )

    if has_zone:
        utc = moment.astimezone(UTC)
        confidence = TimeConfidence.EXPLICIT_OFFSET
    elif zone is not None:
        utc, zone_flags = _local_to_utc(moment, zone)
        flags.extend(zone_flags)
        confidence = TimeConfidence.DECLARED_ZONE
    else:
        return NormalizedTimestamp(
            None,
            original,
            declared_timezone,
            TimeConfidence.UNKNOWN_ZONE,
            flags=("NO_TIME_ZONE",),
        )

    if utc < EARLIEST_PLAUSIBLE:
        flags.append("IMPLAUSIBLY_OLD")
    if observed_at is not None:
        if observed_at.tzinfo is None:
            raise ValueError("observed_at must be timezone-aware")
        if utc > observed_at + FUTURE_TOLERANCE:
            flags.append("FUTURE_TIMESTAMP")
    return NormalizedTimestamp(utc, original, declared_timezone, confidence, flags=tuple(flags))
