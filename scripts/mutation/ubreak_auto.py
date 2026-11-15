"""ubreak_auto.py <file under apps/web> <vitest args>: break every operator and boolean one at a time.

Mutants are made by position (no uniqueness needed): ===/!==, &&/||, >=/>/<=/<, true/false, ?? and
+1/-1 on small integers. Lines that are comments, imports or type-only are skipped. A mutant that
hangs is killed after TIMEOUT and counts as caught; the file is always restored from its backup; a
stale backup/lock refuses a run. Prints one line per mutant: CAUGHT/MISSED, the line number and the
original line. (`> -> >=` on JSX markup is noise: it adds a stray "=" text node.)
"""

import os
import pathlib
import re
import shutil
import subprocess
import sys

TIMEOUT = 240
os.chdir(pathlib.Path(__file__).resolve().parents[2] / "apps" / "web")
path, tests = sys.argv[1], sys.argv[2]
backup, lock = path + ".breakbak", path + ".breaklock"
if os.path.exists(backup) or os.path.exists(lock):
    sys.exit(f"refusing: {backup} or {lock} exists")

OPERATORS = [
    (re.compile(r"==="), "!=="),
    (re.compile(r"!=="), "==="),
    (re.compile(r"&&"), "||"),
    (re.compile(r"\|\|"), "&&"),
    (re.compile(r">="), ">"),
    (re.compile(r"<="), "<"),
    (re.compile(r"(?<![=!<>-])>(?![=>])(?! *\()"), ">="),
    (re.compile(r"\btrue\b"), "false"),
    (re.compile(r"\bfalse\b"), "true"),
    (re.compile(r"\?\?"), "&&"),
    (re.compile(r" \+ 1\b"), " + 2"),
    (re.compile(r" - 1\b"), " - 2"),
]
SKIP = re.compile(r"^\s*(//|\*|/\*|import\b|export (type|interface)\b|type\b|interface\b)")

text = open(path, newline="", encoding="utf-8").read()
lines = text.split("\n")
mutants = []
offset = 0
for number, line in enumerate(lines, 1):
    if not SKIP.match(line):
        code = line.split(" //")[0]
        for pattern, replacement in OPERATORS:
            for match in pattern.finditer(code):
                mutants.append((number, offset + match.start(), offset + match.end(), replacement, line))
    offset += len(line) + 1

open(lock, "w").write(str(os.getpid()))
shutil.copy(path, backup)
try:
    for number, start, end, replacement, line in mutants:
        mutated = text[:start] + replacement + text[end:]
        open(path, "w", newline="", encoding="utf-8").write(mutated)
        proc = subprocess.Popen(
            f"npx vitest run {tests}", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            code = proc.wait(timeout=TIMEOUT)
            verdict = "CAUGHT " if code else "MISSED "
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            verdict = "CAUGHT(timeout) "
        print(f"{verdict}{number}: {line.strip()[:90]}  [{text[start:end]} -> {replacement}]", flush=True)
finally:
    shutil.copy(backup, path)
    os.remove(backup)
    os.remove(lock)
print("restored", path, flush=True)
