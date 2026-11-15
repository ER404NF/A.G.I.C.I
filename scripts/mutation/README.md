# Break-checks (mutation checks by hand)

Every guard added to the code is broken once, on purpose, to prove a test notices. These two helpers
do the breaking; both restore the file from a backup when they finish and refuse to run if a backup
or lock from a killed run is still there (restore it by hand first, then delete the `.breakbak` and
`.breaklock`). Neither belongs in CI.

* `bc_generic.py <src file> "<test file|test file>" <breaks.json>` (run from `apps/api`): `breaks.json`
  is a list of `[old, new]` text pairs, each `old` occurring exactly once. Prints CAUGHT or MISSED per
  pair. A MISSED line is either a missing test or an equivalent change (a mutant that cannot change
  behaviour): decide which, then add the test or simplify the code.
* `ubreak_lines.py <file under apps/web> "<vitest args>" <old> <new> [...]`: the same, but for exact text pairs
  (to re-check a survivor after adding a test).
* `ubreak_auto.py <file under apps/web> "<vitest args>"`: breaks every comparison, `&&`/`||`, boolean
  and `+/- 1` in the file, one at a time. `> -> >=` lines inside JSX markup are noise.

Do not edit the file under test, or run the project's formatter on it, while a run is going: the run
restores its own backup at the end and would discard the edit.
