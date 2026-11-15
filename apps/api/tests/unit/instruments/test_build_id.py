"""Deterministic instrument_master_build_id (M3.10)."""

from __future__ import annotations

from trading_platform.instruments.build_id import (
    DecisionInput,
    SnapshotInput,
    compute_build_id,
)

A = SnapshotInput("nasdaq_listed", "a" * 64, "nasdaq_listed_pipe", "1")
B = SnapshotInput("nasdaq_other_listed", "b" * 64, "nasdaq_otherlisted_pipe", "1")
D1 = DecisionInput("POSSIBLE_SYMBOL_CHANGE", "ACCEPTED", "OLDX", "NEWX")
D2 = DecisionInput("POSSIBLE_SYMBOL_CHANGE", "REJECTED", "FOO", "BAR")


def test_same_inputs_give_the_same_id() -> None:
    assert compute_build_id([A, B], [D1]) == compute_build_id([A, B], [D1])
    assert compute_build_id([A, B], [D1]).startswith("imb_")


def test_snapshot_order_matters_but_decision_order_does_not() -> None:
    assert compute_build_id([A, B], []) != compute_build_id([B, A], [])
    assert compute_build_id([A], [D1, D2]) == compute_build_id([A], [D2, D1])


def test_every_input_changes_the_id() -> None:
    base = compute_build_id([A], [D1])
    changed_hash = SnapshotInput(A.source_id, "c" * 64, A.parser_id, A.parser_version)
    changed_parser = SnapshotInput(A.source_id, A.content_sha256, A.parser_id, "2")
    assert compute_build_id([changed_hash], [D1]) != base
    assert compute_build_id([changed_parser], [D1]) != base
    assert compute_build_id([A], [D1, D2]) != base
    assert compute_build_id([A], [D1], reconciliation_rules_version="2") != base
    assert compute_build_id([A], [D1], normalization_version="2") != base
    assert compute_build_id([A, B], [D1]) != base


def test_empty_universe_has_a_stable_id() -> None:
    assert compute_build_id([], []) == compute_build_id([], [])
