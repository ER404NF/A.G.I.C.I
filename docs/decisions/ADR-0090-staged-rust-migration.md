# ADR-0090 --- A staged migration of the platform to Rust, starting with a pilot

Status: Proposed. Phases 0-1 (a Rust toolchain and one pilot crate) were authorized by the owner on 2026-11-20 and
the pilot is built (see "Pilot results"). Phases 2-5 are NOT authorized by this ADR: they need a new decision after
the owner has reviewed the pilot.

Date: 2026-11-20

## Context

The owner wants to rewrite the platform in Rust. Today it is a Python 3.13 modular monolith (FastAPI, SQLAlchemy,
Alembic) on PostgreSQL with Parquet/DuckDB for local history, and a React/Vite/TypeScript frontend generated from
the API's OpenAPI contract. The backend is about 74k source lines with about 6,700 tests (84k lines); the frontend is
about 220 source files with about 1,800 unit tests. The execution side (broker, orders; M15/M16) is not built.

`AGENTS.md` forbids silently changing the selected architecture and requires an ADR for dependency major-version
changes, and M01 fixes the baseline stack. A rewrite of this size is an architecture change, so it is decided here,
in the open, before any Rust is written.

**Open item (the owner to record):** the primary reason for the migration (speed, a single deployable binary,
learning Rust, or correctness). It decides how far phases 3-5 go; it has not been stated yet and is not assumed here.

## Source requirements

`AGENTS.md` (hard rules: no silent architecture change; no credentials to AI components; no AI execution authority;
no LIVE; point-in-time semantics; never weaken a test); `spec/milestones/M01.md` M1.2.1 (runtime matrix);
ADR-0001 (modular monolith), ADR-0002 (PostgreSQL is the primary store), ADR-0005 (the OpenAPI contract),
ADR-0006 (Parquet/DuckDB), ADR-0078 (a development-only oracle for indicator parity: the precedent for checking a
second implementation against a reference).

## Decision

1. **Migrate in stages, behind three seams that do not move:** (a) the HTTP/WebSocket contract
   (`packages/contracts/openapi.json` and the generated frontend types), so the frontend is untouched and the drift
   check keeps working; (b) the PostgreSQL schema, with Alembic the source of truth until the last phase, so Python
   and Rust can run against one database; (c) the existing Python test suite as the oracle, including the TA-Lib
   parity tests. No big-bang rewrite.
2. **Phases:** 0 toolchain and workspace; 1 pure-logic crates exposed to Python through PyO3 (a pilot first, then
   indicators, bar aggregation, parsers); 2 I/O services (job worker, provider adapters, live market-data
   runtime); 3 the API layer, behind a path-routing proxy; 4 the assistant and CLI; 5 retire Python and move the
   migrations. **Only phases 0 and 1's pilot are authorized now.**
3. **The pilot:** a Rust port of `news/domain/timestamps.py` (`normalize_timestamp`, M9.13), chosen because it is
   small, has strong tests, and leans hard on interpreter behavior that Python got wrong in practice (RFC 822 zones,
   `zoneinfo`, DST gaps and folds). Layout: `crates/agici-timestamps` (pure Rust, no Python types) and
   `crates/agici-py` (the PyO3 binding, imported as `agici_native`).
   * The Python implementation stays the reference **and the default**. The Rust one is selected only by
     `AGICI_TIMESTAMPS_IMPL=rust`. The pilot adds no dependency to `apps/api/pyproject.toml` or `uv.lock`; the
     extension is built separately (`maturin develop`) for the tests.
   * Parity is defined by a **differential corpus**: every existing test vector plus a generated one (ISO and RFC
     822 variants, every offset and zone-name form, fractional seconds, whitespace, garbage, and each DST
     transition of several zones at minute granularity). The existing news tests must also pass with the flag on.
     A text on which the two differ is either fixed in Rust or recorded here as a deliberate difference with its
     reason; it is never waved through.
   * **The port is partial by design.** CPython's `fromisoformat` and `parsedate_tz` accept far more than any feed
     sends (week dates, any single character as the separator, Unicode digits, `1_0` as ten). The port answers
     only the realistic grammar and returns "not mine" for everything else, so the Python reference answers
     those; inside its grammar it must be identical. It can therefore only ever agree with Python or step aside.
4. **Rules for any Rust in this repository:** a pinned toolchain (`rust-toolchain.toml`); `cargo fmt --check`,
   `cargo clippy -- -D warnings`, `cargo test` and a dependency audit in CI; a committed `Cargo.lock`; no `unsafe`
   without a written reason; time through `jiff` with its bundled tz database (no dependence on the operating
   system's zone files); no panics across the PyO3 boundary (errors are returned and raised as Python exceptions).
   The `AGENTS.md` hard rules are carried into Rust as tests, not dropped.
5. **No change to the existing stack's versions.** The Python suite must stay green with the Rust path off and on.

## Alternatives considered

* **Rewrite everything at once.** Rejected: it discards the oracle (6,700 tests), produces no feature for months,
  and cannot be reviewed incrementally.
* **Stay on Python and optimize.** Not excluded; it remains the fallback if the pilot's costs outweigh its value.
* **Hybrid: write only the new execution/risk engine (M15/M16) in Rust and keep working Python.** Not excluded and
  needs no decision now: it is a valid stopping point after phase 2, and phases 0-1 are identical for it.
* **Rust as separate services from the start, with no PyO3.** Rejected for pure logic (it would put a network hop
  and a deployment in front of a function); it is the plan for the I/O phases.

## Consequences

* The build chain gets heavier: a Rust toolchain (and the MSVC C++ build tools on Windows), `maturin`, a changed
  Docker build and CI cache. Contributors need Rust to run the Rust path; nobody does to run the default path.
* Two implementations exist during a phase. Differential tests are the cost of that, and the Python copy is removed
  at cutover, not kept indefinitely.
* tz database versions can differ between `zoneinfo`/`tzdata` and `jiff`'s bundled snapshot; the corpus covers
  transitions and the versions are recorded in the test output.

## Security/risk impact

A new supply chain (crates.io) is added: the lockfile is committed and an audit runs in CI. The pilot crate does no
network or file access and sees no secrets. Rust removes a class of memory-safety faults but not logic faults
(a placeholder date, a mislabeled provenance), which is why the tests and the spec, not the language, carry
correctness. No change to authentication, sessions, credentials, or the paper-only rule.

## Migration/rollback

The pilot changes no data, schema, API contract or default behavior. Rollback is unsetting
`AGICI_TIMESTAMPS_IMPL` (or not installing the extension) and deleting `crates/`.

## Revisit trigger

After the pilot: the corpus has zero unexplained differences, the CI and Windows build costs are measured, and the
owner has recorded the primary driver. Then decide: stop, hybrid, or continue to phase 2. Also revisit if any step
would need a database or API-contract change.

## Verification sources

`apps/api/src/trading_platform/news/domain/timestamps.py` and its tests in
`apps/api/tests/unit/news/test_news_domain.py`; `AGENTS.md`; `docs/decisions/ADR-0078-m06-ta-lib-parity-dependency-group-and-the-rsi-flat-window-finding.md`;
`packages/contracts/openapi.json`; `.github/workflows/`.

## Pilot results (2026-11-20)

**Built:** `crates/agici-timestamps` (pure Rust) and `crates/agici-py` (the PyO3 binding, imported as
`agici_native`), about 720 lines of Rust including its tests; `rust-toolchain.toml`; `.github/workflows/rust.yml`;
`apps/api/tests/differential/`. The Python module gained a dispatcher: `normalize_timestamp` uses the port only
when `AGICI_TIMESTAMPS_IMPL=rust`, and `normalize_timestamp_reference` is the pure-Python code. No dependency was
added to `apps/api/pyproject.toml` or `uv.lock`; the Rust side locks 24 packages in `Cargo.lock`.

**Versions:** rustc and cargo 1.100.0 (pinned), `jiff` 1.0.1 with `jiff-tzdb` 1.0.0 (the bundled tz database),
`pyo3` 0.30.1 (abi3, Python 3.13 and later), `maturin` 1.16.0 (installed as a `uv tool`, not a project dependency).
The Python side reads the `tzdata` package 2026d.

**Parity.** 21 differential tests pass: the common feed formats; about 15,000 ISO shapes across zones; 20,000
RFC 822 shapes; every daylight-saving transition of 13 zone-years at 15-minute steps (including Casablanca, Sao
Paulo 2018, Samoa's 2011 date-line skip, Lord Howe's 30-minute shift, Istanbul 1910 and 2016, New York 1883, 2007
and 2040); a 40,000-case mutation fuzz; unknown-zone errors; and the future-flag boundary. A one-off run of
1,000,000 mutated texts with fresh seeds found 0 differences and 0 crashes of the reference. The port answers
100% of the common formats and 4.3% of mutated texts (the rest go to Python, by design).

**The harness can fail.** An injected `>` to `>=` in the future-timestamp comparison was caught by the explicit
boundary test and NOT by the random fuzz. For later phases: equality boundaries need explicit cases; random
inputs do not find them.

**Bugs the pilot found in the Python, both fixed with regression tests.** A zone-less or unknown-zone RFC 822 time
was read as an explicit UTC (CPython's `parsedate_tz` reports offset 0, not None). And a time whose UTC instant is
outside years 1-9999, such as the common sentinel `9999-12-31T23:59:59` once a zone is applied, raised an uncaught
`OverflowError`; it is now UNPARSEABLE with an `OUT_OF_RANGE` flag.

**Speed** (per call, this machine, 100,000 repeats): the Python reference averages 4.1 microseconds; the Rust port
through the Python wrapper 2.6; the Rust function alone 0.37. For ISO texts the wrapper path is no faster than Python
(1.96 against 1.31-1.69), because CPython's `fromisoformat` is already C; the gain is about 2x for RFC 822 and
declared-zone texts. **Swapping a leaf function behind Python buys little: the cost is the Python-object work at the
boundary on every call. Speed comes only from moving whole pipelines, so the boundary is not crossed per item.**
That bears directly on the owner's open driver and on how far phases 2-5 are worth taking.

**Cost.** A release rebuild of both crates takes about 20 seconds; a first build downloads a few dozen crates. The
toolchain installed without administrator rights and the C++ build tools were already present. The CI workflow
(`rust.yml`) is written and its YAML is valid, but it has not run on GitHub yet.
