"""Regenerate docs/generated/market-data-sources.md from the source policy and limits.

    cd apps/api && uv run python ../../scripts/generate_market_data_sources.py
"""

from __future__ import annotations

from pathlib import Path

from trading_platform.marketdata.docs_gen import render_market_sources_doc

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    target = ROOT / "docs" / "generated" / "market-data-sources.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_market_sources_doc(), encoding="utf-8", newline="\n")
    print(f"wrote {target.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
