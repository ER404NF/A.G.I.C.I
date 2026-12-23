"""Generate or verify the deterministic M06 indicator documentation."""

from __future__ import annotations

import argparse
from pathlib import Path

from trading_platform.indicators.documentation import generated_documents

REPO_ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="fail when a generated file is absent or stale"
    )
    args = parser.parse_args(argv)
    stale: list[str] = []
    for relative, expected in generated_documents().items():
        path = REPO_ROOT / relative
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                stale.append(relative)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(expected, encoding="utf-8", newline="\n")
        print(f"wrote {relative}")
    if stale:
        print("stale generated indicator documentation: " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
