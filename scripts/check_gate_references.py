"""check_gate_references.py: every test a gate file names must exist where the gate says it does.

Reads docs/evidence/M01-gate.md .. M09-gate.md (and any other *-gate.md) and checks four kinds of
reference, so a row can never be PASS on a test that is not there (found once by an independent
re-check: M05-gate row 110 named the wrong test file):

1. a file name (`x.test.tsx`, `x.spec.ts`, `test_x.py`) must exist under apps/web or apps/api/tests;
2. `file.test.tsx 'quoted title'` / `file.spec.ts 'title'`: the title must occur in THAT file; a gate row
   may abbreviate a long title with ` ... `, so each fragment around it must occur, in order;
3. `test_file.py::test_name`: the name must be defined in that file;
4. a bare backticked `test_name` must be a test function in some backend test file, or the stem of one.

Only the M01-M09 gate files are read: M10 is outside the foundation closeout.

Exit status 1 and a list when anything is missing. Run from the repository root:

    python scripts/check_gate_references.py [--quiet]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "evidence"
SEARCH_ROOTS = [ROOT / "apps" / "web" / "src", ROOT / "apps" / "web" / "e2e", ROOT / "apps" / "api" / "tests"]
SKIP_PARTS = {"node_modules", ".venv", "__pycache__", "dist"}

FILE_NAME = re.compile(r"(?<![\w/.-])([\w.-]+\.(?:test\.tsx?|spec\.ts)|test_[\w]+\.py)\b")
TS_TITLE = re.compile(r"([\w.-]+\.(?:test\.tsx?|spec\.ts))\s+'([^'\n]{6,})'")
PY_NODE = re.compile(r"(test_[\w]+\.py)::(\w+)")
BARE_TEST = re.compile(r"`(test_[a-z0-9_]{6,})`")


def title_in(title: str, text: str) -> bool:
    """True when every fragment of ``title`` (split at ` ... `) occurs in ``text``, in order."""

    position = 0
    for fragment in (f.strip() for f in re.split(r"\s*\.\.\.\s*", title) if f.strip()):
        found = text.find(fragment, position)
        if found < 0:
            return False
        position = found + len(fragment)
    return True


def index_files() -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = {}
    for base in SEARCH_ROOTS:
        for path in base.rglob("*"):
            if path.is_file() and not (SKIP_PARTS & set(path.parts)):
                found.setdefault(path.name, []).append(path)
    return found


def main() -> int:
    quiet = "--quiet" in sys.argv
    files = index_files()
    texts: dict[Path, str] = {}

    def text_of(path: Path) -> str:
        if path not in texts:
            texts[path] = path.read_text(encoding="utf-8", errors="replace")
        return texts[path]

    backend_tests = [p for name, paths in files.items() if name.startswith("test_") for p in paths]
    problems: list[str] = []
    checked = 0
    gates = sorted(EVIDENCE.glob("M0[1-9]-gate.md"))
    for gate in gates:
        for number, line in enumerate(gate.read_text(encoding="utf-8").splitlines(), start=1):
            where = f"{gate.name}:{number}"
            for name in sorted(set(FILE_NAME.findall(line))):
                checked += 1
                if name not in files:
                    problems.append(f"{where}: no file named {name}")
            for name, title in TS_TITLE.findall(line):
                checked += 1
                paths = files.get(name, [])
                if paths and not any(title_in(title, text_of(p)) for p in paths):
                    problems.append(f"{where}: '{title}' is not in {name}")
            for name, node in PY_NODE.findall(line):
                checked += 1
                paths = files.get(name, [])
                if paths and not any(re.search(rf"def {node}\b", text_of(p)) for p in paths):
                    problems.append(f"{where}: {name} has no {node}")
            for node in sorted(set(BARE_TEST.findall(line))):
                checked += 1
                is_stem = f"{node}.py" in files
                if not is_stem and not any(
                    re.search(rf"def {node}\b", text_of(p)) for p in backend_tests
                ):
                    problems.append(f"{where}: no backend test or test file named {node}")
    if not quiet or problems:
        print(f"checked {checked} references in {len(gates)} gate files")
    for problem in problems:
        print("MISSING", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
