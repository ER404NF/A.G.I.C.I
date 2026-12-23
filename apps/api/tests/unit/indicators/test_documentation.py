"""The M06 catalog and parity report are complete, deterministic and checked in."""

from pathlib import Path

from trading_platform.indicators.documentation import (
    GENERATED_NOTICE,
    TA_LIB_PARITY,
    generated_documents,
    render_indicator_catalog,
    render_parity_report,
)
from trading_platform.indicators.registry import ALGORITHMS, INDICATOR_DOCUMENTATION

REPO_ROOT = Path(__file__).resolve().parents[5]


def test_catalog_metadata_covers_the_registry_and_every_required_field() -> None:
    assert set(INDICATOR_DOCUMENTATION) == set(ALGORITHMS)
    catalog = render_indicator_catalog()
    for indicator_id, definition in ALGORITHMS.items():
        assert f"## {definition.label} (`{indicator_id}`)" in catalog
        assert "- Aliases:" in catalog
        assert "- Algorithm version:" in catalog
        assert "- Required inputs:" in catalog
        assert "- Warm-up at defaults:" in catalog
        assert "- Outputs:" in catalog
        assert "- Pane policy:" in catalog
        assert "- Source:" in catalog


def test_parity_report_classifies_every_indicator_without_claiming_tradingview() -> None:
    assert set(TA_LIB_PARITY) == set(ALGORITHMS)
    report = render_parity_report()
    assert "TradingView parity is **not claimed**" in report
    assert "TRADINGVIEW_V6_REFERENCE` therefore remains unsupported" in report
    assert report.count("OWNER EXPORT REQUIRED; no claim") == len(ALGORITHMS)


def test_generated_documents_are_current_and_identify_the_generator() -> None:
    documents = generated_documents()
    assert set(documents) == {
        "docs/generated/indicators.md",
        "docs/generated/indicator-parity.md",
    }
    for relative, expected in documents.items():
        path = REPO_ROOT / relative
        assert path.read_text(encoding="utf-8") == expected
        assert GENERATED_NOTICE in expected
