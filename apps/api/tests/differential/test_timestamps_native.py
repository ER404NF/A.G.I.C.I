"""Differential tests: the Rust port of ``normalize_timestamp`` against the Python reference.

(ADR-0090.) The port answers only the shapes it handles and steps aside (returns None) for
everything else, so the invariant is simple and total: **whenever Rust answers, its answer equals
the reference's, exactly** (result, flags, and the error for a bad zone). The reference must also
never crash on any text.

These need the compiled extension (``maturin develop`` in ``crates/agici-py``) and are skipped
without it, which is the default developer and CI setup until the Rust job is enabled.
"""

from __future__ import annotations

import random
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from trading_platform.news.domain import timestamps as ts

agici_native = pytest.importorskip("agici_native")
NATIVE: Callable[..., Any] = agici_native.normalize_timestamp

OBSERVED = datetime(2026, 9, 18, 12, 0, tzinfo=UTC)
ZONES: list[str | None] = [
    None,
    "UTC",
    "Europe/Istanbul",
    "America/New_York",
    "Europe/London",
    "Asia/Kolkata",
    "Australia/Lord_Howe",
    "Pacific/Apia",
    "Africa/Casablanca",
    "America/Sao_Paulo",
]

Outcome = tuple[str, Any]


def outcome(call: Callable[[], Any]) -> Outcome:
    try:
        return "ok", call()
    except Exception as error:  # noqa: BLE001 - the point is to compare whatever happens
        return "raises", (type(error).__name__, str(error))


def reference_of(text: str, zone: str | None, observed: datetime | None) -> Outcome:
    return outcome(
        lambda: ts.normalize_timestamp_reference(text, declared_timezone=zone, observed_at=observed)
    )


def native_of(text: str, zone: str | None, observed: datetime | None) -> Outcome:
    return outcome(lambda: ts.native_answer(NATIVE, text, zone, observed))


class Tally:
    """Compares the two implementations over many cases and collects every disagreement."""

    def __init__(self) -> None:
        self.cases = 0
        self.answered = 0
        self.mismatches: list[str] = []
        self.crashes: list[str] = []

    def check(self, text: str, zone: str | None = None, observed: datetime | None = None) -> None:
        self.cases += 1
        reference = reference_of(text, zone, observed)
        if reference[0] == "raises" and not _expected_error(reference[1], zone, observed):
            self.crashes.append(f"{text!r} zone={zone!r}: {reference[1]}")
        native = native_of(text, zone, observed)
        if native == ("ok", None):
            return  # the port stepped aside: the reference decides, nothing to compare
        self.answered += 1
        if native != reference:
            self.mismatches.append(
                f"{text!r} zone={zone!r} observed={observed}\n"
                f"  rust:   {native}\n  python: {reference}"
            )

    def assert_clean(self) -> None:
        assert not self.crashes, "the reference crashed:\n" + "\n".join(self.crashes[:10])
        assert not self.mismatches, (
            f"{len(self.mismatches)} of {self.answered} answered cases differ, e.g.:\n"
            + "\n".join(self.mismatches[:8])
        )


def _expected_error(error: tuple[str, str], zone: str | None, observed: datetime | None) -> bool:
    """The only errors the reference may raise: an unknown configured zone, a naive observed_at."""

    name, message = error
    return name == "ValueError" and (
        message.startswith("unknown time zone") or message == "observed_at must be timezone-aware"
    )


# -- the corpora -------------------------------------------------------------------------------
DATES = [
    "2026-09-18", "2024-02-29", "2025-02-29", "2026-12-31", "2000-01-01", "1990-01-01",
    "1989-12-31", "1970-01-01", "1900-01-01", "2040-07-01", "2099-12-31", "0001-01-01",
    "9999-12-31", "2026-04-31", "2026-13-01", "2026-00-10",
]  # fmt: skip
TIMES = [
    "00:00:00", "12:30:00", "23:59:59", "23:59:60", "24:00:00", "12:30:00.5",
    "12:30:00.123456", "12:30:00.1234567", "12:30", "08:05:09",
]  # fmt: skip
ZONE_SUFFIXES = [
    "",
    "Z",
    "z",
    "+03:00",
    "-05:00",
    "+0530",
    "-0000",
    "+05",
    "+23:59",
    "+24:00",
    "+01:75",
]


def iso_texts() -> list[str]:
    texts: list[str] = []
    for date in DATES:
        for time in TIMES:
            for d, t in (
                (date, time),
                (date.replace("-", ""), time),
                (date, time.replace(":", "")),
                (date.replace("-", ""), time.replace(":", "")),
            ):
                for separator in ("T", " "):
                    texts.extend(f"{d}{separator}{t}{suffix}" for suffix in ZONE_SUFFIXES)
        texts.extend((date, date.replace("-", "")))
    return texts


def rfc822_texts(count: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    day_names = ["", "Fri, ", "Fri ", "Friday, ", "fri, ", "FRI, "]
    days = ["18", "8", "08", "31", "29", "30"]
    months = ["Sep", "sep", "SEP", "September", "Feb", "May", "may", "Dec"]
    years = ["2026", "26", "1999", "99", "69", "68", "0001", "0099", "2024", "2025", "1900", "9999"]
    times = ["12:30:00", "12:30", "9:05:07", "23:59:59", "00:00", "24:00:00", "12:30:60"]
    zones = [
        "", " GMT", " gmt", " UT", " UTC", " Z", " EST", " EDT", " PST", " +0000", " -0000",
        " +0300", " -0530", " +9999", " +0075", " TRT", " CEST", " XYZ", " +03:00", " +00000",
        " 0300",
    ]  # fmt: skip
    return [
        f"{rng.choice(day_names)}{rng.choice(days)} {rng.choice(months)} {rng.choice(years)} "
        f"{rng.choice(times)}{rng.choice(zones)}"
        for _ in range(count)
    ]


def transitions(zone_name: str, year: int) -> list[datetime]:
    """The UTC instants of ``year`` at which a zone's offset changes (found by scanning)."""

    zone = ZoneInfo(zone_name)
    start = datetime(year, 1, 1, tzinfo=UTC)
    previous = start.astimezone(zone).utcoffset()
    found: list[datetime] = []
    for step in range(1, 366 * 48):
        instant = start + timedelta(minutes=30 * step)
        current = instant.astimezone(zone).utcoffset()
        if current != previous:
            found.append(instant)
        previous = current
    return found


DST_CASES = [
    ("America/New_York", 2026), ("America/New_York", 2007), ("America/New_York", 2040),
    ("America/New_York", 1883), ("Europe/London", 2026), ("Europe/London", 1971),
    ("Australia/Lord_Howe", 2026), ("Europe/Istanbul", 2016), ("Europe/Istanbul", 1910),
    ("Africa/Casablanca", 2026), ("America/Sao_Paulo", 2018), ("Pacific/Apia", 2011),
    ("Asia/Tehran", 2022),
]  # fmt: skip


def dst_texts(zone_name: str, year: int) -> list[str]:
    zone = ZoneInfo(zone_name)
    texts: list[str] = []
    for instant in transitions(zone_name, year):
        local = instant.astimezone(zone).replace(tzinfo=None)
        for k in range(-12, 13):  # three hours either side, every quarter of an hour
            moment = local + timedelta(minutes=15 * k)
            texts.append(moment.strftime("%Y-%m-%dT%H:%M:%S"))
            texts.append(moment.strftime("%Y-%m-%d %H:%M"))
    return texts


def mutate(rng: random.Random, text: str) -> str:
    alphabet = "0123456789 :-+.,TZzGMTESTabcdefXYZ/_()\t\x00\x1f ٠é"
    chars = list(text)
    for _ in range(rng.randint(1, 3)):
        operation = rng.choice(("replace", "delete", "insert", "swap", "duplicate"))
        index = rng.randrange(len(chars)) if chars else 0
        if operation == "insert" or not chars:
            chars.insert(index, rng.choice(alphabet))
        elif operation == "replace":
            chars[index] = rng.choice(alphabet)
        elif operation == "delete":
            del chars[index]
        elif operation == "swap" and index + 1 < len(chars):
            chars[index], chars[index + 1] = chars[index + 1], chars[index]
        elif operation == "duplicate":
            chars.insert(index, chars[index])
    return "".join(chars)


# -- the tests ---------------------------------------------------------------------------------
COMMON = [
    "2026-09-18T12:30:00Z",
    "20260918T123000Z",
    "2026-09-18T15:30:00+03:00",
    "2026-09-18T15:30:00+0300",
    "2026-09-18T15:30:00.123456Z",
    "2026-09-18 15:30:00",
    "2026-09-18T15:30:00",
    "Fri, 18 Sep 2026 12:30:00 GMT",
    "Fri, 18 Sep 2026 15:30:00 +0300",
    "Fri, 18 Sep 2026 08:30:00 EDT",
    "Fri, 18 Sep 2026 15:30:00",
    "18 Sep 2026 12:30 UT",
]


def test_the_common_feed_formats_are_answered_by_rust_and_agree_with_python() -> None:
    tally = Tally()
    for text in COMMON:
        for zone in ZONES:
            tally.check(text, zone)
            tally.check(text, zone, OBSERVED)
    tally.assert_clean()
    for text in COMMON:  # a port that always stepped aside would pass the invariant for nothing
        assert native_of(text, "Europe/Istanbul", None) != ("ok", None), text


def test_iso_shapes_across_zones() -> None:
    tally = Tally()
    texts = iso_texts()
    rng = random.Random(1)
    for text in texts:
        for zone in (None, *rng.sample([z for z in ZONES if z], 3)):
            tally.check(text, zone, OBSERVED if rng.random() < 0.15 else None)
    tally.assert_clean()
    assert tally.answered > 0.3 * tally.cases, "the port should answer a good share of these"


def test_rfc822_shapes_across_zones() -> None:
    tally = Tally()
    rng = random.Random(2)
    for text in rfc822_texts(20_000, seed=3):
        zone = rng.choice(ZONES)
        tally.check(text, zone, OBSERVED if rng.random() < 0.15 else None)
    tally.assert_clean()
    assert tally.answered > 0.1 * tally.cases


@pytest.mark.parametrize(("zone_name", "year"), DST_CASES)
def test_every_daylight_saving_transition_agrees(zone_name: str, year: int) -> None:
    tally = Tally()
    texts = dst_texts(zone_name, year)
    assert texts, f"{zone_name} has no transition in {year}"
    for text in texts:
        tally.check(text, zone_name)
    tally.assert_clean()
    assert tally.answered == tally.cases, "a plain local time in a known zone is the port's job"


def test_a_mutation_fuzz_never_makes_rust_disagree_or_python_crash() -> None:
    rng = random.Random(4)
    seeds = [*COMMON, *rng.sample(iso_texts(), 400), *rfc822_texts(400, seed=5)]
    tally = Tally()
    for _ in range(40_000):
        text = mutate(rng, rng.choice(seeds))
        tally.check(text, rng.choice(ZONES), OBSERVED if rng.random() < 0.15 else None)
    tally.assert_clean()


def test_an_unknown_or_malformed_declared_zone_raises_the_same_error_either_way() -> None:
    tally = Tally()
    for zone in ("Mars/Olympus", "", "UTC+3", "../escape", "Europe/Istanbul "):
        for text in ("2026-09-18T12:30:00Z", "2026-09-18T12:30:00", "garbage"):
            tally.check(text, zone)
    tally.assert_clean()


def test_the_future_flag_boundary_is_exact() -> None:
    tally = Tally()
    five_minutes = timedelta(minutes=5)
    for text in ("2026-09-18T12:05:00Z", "Fri, 18 Sep 2026 12:05:00 GMT"):
        for delta in (
            timedelta(0),
            timedelta(microseconds=1),
            -timedelta(microseconds=1),
            timedelta(seconds=1),
        ):
            tally.check(text, None, OBSERVED + delta)
            tally.check(text, None, OBSERVED + delta - five_minutes)
    tally.assert_clean()


def test_a_naive_observed_at_is_left_to_the_reference() -> None:
    assert ts.native_answer(NATIVE, "2026-09-18T12:30:00Z", None, datetime(2026, 9, 18)) is None
    with pytest.raises(ValueError, match="timezone-aware"):
        ts.normalize_timestamp("2026-09-18T12:30:00Z", observed_at=datetime(2026, 9, 18))


def test_the_environment_switch_selects_the_port_and_changes_nothing_else() -> None:
    code = (
        "from trading_platform.news.domain import timestamps as t\n"
        "assert t._native_normalize is not None\n"
        "r = t.normalize_timestamp('2026-09-18T15:30:00', declared_timezone='Europe/Istanbul')\n"
        "print(r.utc.isoformat(), r.confidence.value, r.flags)\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed arguments, our own interpreter
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={**__import__("os").environ, "AGICI_TIMESTAMPS_IMPL": "rust"},
    )
    assert result.stdout.strip() == "2026-09-18T12:30:00+00:00 DECLARED_ZONE ()"
