"""Release notes for one version, taken from CHANGELOG.md.

    python release_notes.py --version 0.1.0 --out notes.md

The section "## [0.1.0] - 2026-12-31" (brackets and date optional) up to the next "## " is used. Where
the heading still says "Unreleased", today's date (UTC) is written in the notes; CHANGELOG.md itself is
not changed. A missing or empty section is an error. Standard library only.
"""

import argparse
import datetime
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def section(changelog: str, version: str, today: str) -> str:
    heading = re.compile(rf"^## \[?v?{re.escape(version)}\]?(?![\w.])(.*)$", re.M)
    match = heading.search(changelog)
    if not match:
        raise SystemExit(f'CHANGELOG.md has no section "## [{version}]"')
    rest = changelog[match.end() :]
    following = re.search(r"^## |^\[[^\]]+\]: ", rest, re.M)  # next version, or the link list at the end
    body = rest[: following.start()] if following else rest
    if not re.search(r"^\s*[^\s#]", re.sub(r"<!--.*?-->", "", body, flags=re.S), re.M):
        raise SystemExit(f"the CHANGELOG.md section for {version} is empty")
    title = re.sub("unreleased", today, match.group(1), flags=re.I).strip(" -")
    return f"## {version}{f' - {title}' if title else ''}\n\n{body.strip()}\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    today = datetime.datetime.now(datetime.UTC).date().isoformat()
    text = section((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), args.version, today)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
