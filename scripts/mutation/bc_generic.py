"""bc_generic.py <file> <test file[|test file...]> <breaks.json>: break one thing at a time, report, restore.

Run from apps/api (paths are relative to it). breaks.json is a list of [old, new] text pairs; each old
must occur exactly once in the file. A mutant the tests do not catch is printed as MISSED.

Safe against the failures that have bitten: a mutant that loops forever is killed (process tree) after
TIMEOUT seconds and counts as caught; a second run on the same file is refused (a lock file); the
file is always restored from its backup, and a stale backup left by a killed run is refused rather than
trusted.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys

TIMEOUT = 150
API = pathlib.Path(__file__).resolve().parents[2] / "apps" / "api"

path, test, breaks_file = sys.argv[1], sys.argv[2], sys.argv[3]
breaks = json.load(open(breaks_file, encoding="utf-8"))
backup = path + ".breakbak"
lock = path + ".breaklock"
if os.path.exists(backup) or os.path.exists(lock):
    sys.exit(f"refusing: {backup} or {lock} exists (a run is active or was killed; restore by hand)")
open(lock, "w").write(str(os.getpid()))
shutil.copy(path, backup)
try:
    orig = open(backup, newline="", encoding="utf-8").read()
    crlf = "\r\n" in orig
    norm = orig.replace("\r\n", "\n")
    for old, new in breaks:
        if norm.count(old) != 1:
            print("SKIP", norm.count(old), old[:70].replace("\n", " "), flush=True)
            continue
        t = norm.replace(old, new, 1)
        open(path, "w", newline="", encoding="utf-8").write(t.replace("\n", "\r\n") if crlf else t)
        proc = subprocess.Popen(
            ["uv", "run", "pytest", *test.split("|"), "-q", "-p", "no:cacheprovider", "-x"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=API,
        )
        try:
            code = proc.wait(timeout=TIMEOUT)
            verdict = "CAUGHT " if code else "MISSED "
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            verdict = "CAUGHT(timeout) "
        print(verdict, old[:70].replace("\n", " "), flush=True)
finally:
    shutil.copy(backup, path)
    os.remove(backup)
    os.remove(lock)
print("restored", flush=True)
