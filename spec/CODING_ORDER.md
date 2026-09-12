# CODING_ORDER

**Status:** COMPLETE M00--M17 extraction available.

Implementation remains milestone-gated. The coding agent should load
only the active milestone plus referenced cross-cutting contracts and
authoritative addenda.

``` text
M00 → M01 → M02 → M03 → M04 → M05 → M06 → M07 → M08
    → M09 → M10 → M11 → M12 → M13 → M14 → M15 → M16 → M17
```

A later milestone may be prototyped only when its required upstream
contracts are already frozen or mocked explicitly. LIVE execution
remains locked behind the M16/M17 gates.

## Task readiness

Before coding a task, identify: - objective; - upstream dependencies; -
consumed/produced contracts; - allowed files/components; - external
dependencies requiring re-verification; - tests; - acceptance
evidence; - security/risk constraints; - out-of-scope behavior.

Do not use the 60k-line archive as the normal per-task prompt.
