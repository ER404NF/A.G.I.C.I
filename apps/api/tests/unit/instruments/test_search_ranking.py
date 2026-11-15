"""Ranking heuristics and normalization (M3.11.2, M3.11.4) — pure, no database."""

from __future__ import annotations

import pytest

from trading_platform.instruments.search import (
    BASE_SCORES,
    MatchKind,
    normalize_name_text,
    normalize_symbol_text,
    score_hit,
)


def _score(kind: MatchKind, **overrides: object) -> int:
    args: dict[str, object] = {
        "lifecycle_status": "ACTIVE",
        "test_instrument": False,
        "instrument_type": "EQUITY_COMMON",
        "provider_count": 0,
        "market_mic": "XNAS",
        "requested_mic": None,
        "include_inactive": False,
    }
    args.update(overrides)
    return score_hit(kind, **args)  # type: ignore[arg-type]


def test_base_score_ladder_matches_the_spec() -> None:
    assert [BASE_SCORES[k] for k in MatchKind] == [
        1000, 950, 900, 850, 800, 700, 600, 500, 400, 300,
    ]  # fmt: skip


def test_bonuses_and_penalties() -> None:
    base = _score(MatchKind.SYMBOL_EXACT)
    assert base == 1050  # +50 ACTIVE
    assert _score(MatchKind.SYMBOL_EXACT, provider_count=2) == base + 20
    assert _score(MatchKind.SYMBOL_EXACT, requested_mic="XNAS") == base + 10
    assert _score(MatchKind.SYMBOL_EXACT, requested_mic="XNYS") == base
    assert _score(MatchKind.SYMBOL_EXACT, lifecycle_status="DELISTED") == 1000 - 200
    assert (
        _score(MatchKind.SYMBOL_EXACT, lifecycle_status="DELISTED", include_inactive=True) == 1000
    )
    assert _score(MatchKind.SYMBOL_EXACT, test_instrument=True) == base - 100
    assert _score(MatchKind.SYMBOL_EXACT, instrument_type="UNKNOWN") == base - 50


def test_exact_symbol_beats_any_name_match_even_when_inactive_penalized() -> None:
    inactive_exact = _score(MatchKind.SYMBOL_EXACT, lifecycle_status="INACTIVE")
    active_prefix = _score(MatchKind.NAME_PREFIX)
    assert inactive_exact > active_prefix


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("BRK.B", "brkb"),
        ("brk-b", "brkb"),
        ("BRK/B", "brkb"),
        (" brk b ", "brkb"),
        ("BTC-USD", "btcusd"),
        ("EUR/USD", "eurusd"),
        ("ŞİŞE", "sise"),
        ("THYAO", "thyao"),
    ],
)
def test_symbol_normalization(raw: str, expected: str) -> None:
    assert normalize_symbol_text(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Türk Hava Yolları", "turk hava yollari"),
        ("TURK HAVA", "turk hava"),
        ("Şişecam A.Ş.", "sisecam a s"),
        ("AT&T Inc.", "at and t inc"),
    ],
)
def test_name_normalization(raw: str, expected: str) -> None:
    assert normalize_name_text(raw) == expected
