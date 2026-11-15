"""docs/generated/instrument-sources.md must match config/instrument_master.yaml (M3.27)."""

from __future__ import annotations

from pathlib import Path

from trading_platform.instruments.config import load_instrument_master_config
from trading_platform.instruments.docs_gen import HEADER, render_sources_doc

ROOT = Path(__file__).resolve().parents[4]
CONFIG = ROOT / "config" / "instrument_master.yaml"
DOC = ROOT / "docs" / "generated" / "instrument-sources.md"


def test_generated_doc_is_up_to_date() -> None:
    expected = render_sources_doc(load_instrument_master_config(CONFIG))
    assert DOC.read_text(encoding="utf-8") == expected, (
        "docs/generated/instrument-sources.md is stale; run "
        "`cd apps/api && uv run python ../../scripts/generate_instrument_sources.py`"
    )


def test_doc_lists_every_source_and_every_required_column() -> None:
    config = load_instrument_master_config(CONFIG)
    text = DOC.read_text(encoding="utf-8")
    for column in HEADER:
        assert column in text
    for source_id in [*config.sources, *config.manual_sources]:
        assert f"`{source_id}`" in text
    assert "NOT every tradable security class" in text  # the KAP coverage caveat survives
    assert "not verified" in text  # nothing claims a verification that did not happen
