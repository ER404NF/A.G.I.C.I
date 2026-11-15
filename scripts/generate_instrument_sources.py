"""Regenerate docs/generated/instrument-sources.md from config/instrument_master.yaml.

    cd apps/api && uv run python ../../scripts/generate_instrument_sources.py
"""

from __future__ import annotations

from pathlib import Path

from trading_platform.instruments.config import load_instrument_master_config
from trading_platform.instruments.docs_gen import render_sources_doc

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    config = load_instrument_master_config(ROOT / "config" / "instrument_master.yaml")
    target = ROOT / "docs" / "generated" / "instrument-sources.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_sources_doc(config), encoding="utf-8", newline="\n")
    print(f"wrote {target.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
