"""ubreak_lines.py <file under apps/web> "<vitest args>" <old> <new> [<old> <new> ...]: break by exact text.

Each old text must occur exactly once in the file. Prints CAUGHT or MISSED per pair, restores the
file from its backup at the end, and refuses to run if a backup or lock from a killed run is left.
"""

import os
import pathlib
import shutil
import subprocess
import sys

os.chdir(pathlib.Path(__file__).resolve().parents[2] / "apps" / "web")
path, tests, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
backup, lock = path + ".breakbak", path + ".breaklock"
if os.path.exists(backup) or os.path.exists(lock):
    sys.exit(f"refusing: {backup} or {lock} exists")
open(lock, "w").write(str(os.getpid()))
shutil.copy(path, backup)
try:
    orig = open(backup, newline="", encoding="utf-8").read()
    for old, new in zip(rest[::2], rest[1::2]):
        if orig.count(old) != 1:
            print("SKIP", orig.count(old), old[:60], flush=True)
            continue
        open(path, "w", newline="", encoding="utf-8").write(orig.replace(old, new, 1))
        code = subprocess.run(
            f"npx vitest run {tests}", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode
        print("CAUGHT " if code else "MISSED ", old[:70].replace("\n", " "), flush=True)
finally:
    shutil.copy(backup, path)
    os.remove(backup)
    os.remove(lock)
print("restored")
