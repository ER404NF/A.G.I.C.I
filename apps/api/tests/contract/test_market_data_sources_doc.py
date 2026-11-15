"""docs/generated/market-data-sources.md must match the source policy and limits (M4.148)."""

from __future__ import annotations

from pathlib import Path

from trading_platform.marketdata.docs_gen import (
    ADAPTER_NOTES,
    HEADER,
    NO_ADAPTER,
    render_market_sources_doc,
)
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS
from trading_platform.marketdata.providers.policy import DEFAULT_RULES
from trading_platform.marketdata.providers.registry import BUILTIN_FACTORIES

DOC = Path(__file__).resolve().parents[4] / "docs" / "generated" / "market-data-sources.md"


def test_generated_guide_is_up_to_date() -> None:
    assert DOC.read_text(encoding="utf-8") == render_market_sources_doc(), (
        "docs/generated/market-data-sources.md is stale; run "
        "`cd apps/api && uv run python ../../scripts/generate_market_data_sources.py`"
    )


def test_every_built_in_adapter_has_a_note_and_no_note_describes_a_missing_one() -> None:
    assert set(ADAPTER_NOTES) == set(BUILTIN_FACTORIES)  # a new adapter must be described here


def test_the_adapter_column_follows_the_registry_not_the_host() -> None:
    rows = {
        line.split("|")[1].strip(" `"): line.split("|")[6].strip()
        for line in render_market_sources_doc().splitlines()
        if line.startswith("| `")
    }
    for provider_id in DEFAULT_RULES:
        expected = ADAPTER_NOTES[provider_id] if provider_id in BUILTIN_FACTORIES else NO_ADAPTER
        assert rows[provider_id] == expected
    assert rows["coinbase_exchange"] != NO_ADAPTER  # it exists: the guide must not say it does not


def test_guide_lists_every_provider_and_never_claims_more_than_was_done() -> None:
    text = " ".join(DOC.read_text(encoding="utf-8").split())  # ignore line wrapping
    for column in HEADER:
        assert column in text
    for provider_id in DEFAULT_RULES:
        assert f"`{provider_id}`" in text
    # Alpaca's adapter exists but was never run against the service (no keys); Coinbase's was, since
    # 2026-10-09; yfinance's numbers are still the specification's assumptions
    assert "never been run against the live service" in text
    assert "Alpaca has no adapter" not in text
    assert "read from Alpaca's documentation on 2026-11-05" in text
    assert "yfinance's limits are assumptions" in text
    assert "never verified against the provider" in text
    assert "run against the live service" in text
    assert "UNOFFICIAL_PERSONAL" in text and "never presented as official" in text
    assert "PAPER_EXECUTION" not in text  # no source may serve execution in M4


def test_each_limits_entry_says_where_its_numbers_come_from() -> None:
    for limits in SOURCE_LIMITS.values():
        assert limits.provenance.strip()
    assert "2026-11-05" in SOURCE_LIMITS["alpaca"].provenance
    assert "live service has not been called" in SOURCE_LIMITS["alpaca"].provenance
    assert "assumed" in SOURCE_LIMITS["yahoo_yfinance"].provenance
