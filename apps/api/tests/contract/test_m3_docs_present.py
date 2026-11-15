"""M3.27/M3.28 deliverables exist and say what they claim."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
ADR_TOPICS = [
    "canonical-instrument-uuid",
    "separate-provider-symbols",
    "source-snapshots-and-provenance",
    "postgresql-search",
    "local-watchlists",
    "manual-kap-bootstrap",
    "point-in-time-universe-quality",
    "no-live-provider-search",
]
RUNBOOKS = [
    "instrument-master-refresh.md",
    "kap-manual-import.md",
    "instrument-reconciliation.md",
    "watchlist-import-export.md",
]


@pytest.mark.parametrize("topic", ADR_TOPICS)
def test_each_required_adr_exists_with_status_and_decision(topic: str) -> None:
    matches = list((ROOT / "docs" / "decisions").glob(f"ADR-*-m3-{topic}.md"))
    assert len(matches) == 1, topic
    text = matches[0].read_text(encoding="utf-8")
    assert "Status: Accepted" in text and "## Decision" in text and "## Consequences" in text


@pytest.mark.parametrize("name", RUNBOOKS)
def test_each_required_runbook_exists(name: str) -> None:
    text = (ROOT / "docs" / "runbooks" / name).read_text(encoding="utf-8")
    assert text.startswith("# Runbook")


def test_adr_numbers_are_unique() -> None:
    numbers = [p.name.split("-")[1] for p in (ROOT / "docs" / "decisions").glob("ADR-*.md")]
    assert len(numbers) == len(set(numbers))
