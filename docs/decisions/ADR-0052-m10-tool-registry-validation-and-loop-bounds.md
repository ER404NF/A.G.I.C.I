# ADR-0052 --- M10 tool registry, strict tool-call validation, fail-closed policy and loop bounds

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-19

## Context

The assistant's model is an untrusted planner (M10.7). It asks for tools; the application decides
whether, with what arguments, for whom, and what comes back (M10.8). M10.9 requires strict JSON
Schema validation of every call and lists what is rejected (unknown tool, missing or unexpected
field, malformed identifier, out-of-range window, unauthorized resource). M10.11 makes every such
failure `TOOL_CALL_REJECTED`, with no "best effort" execution on guessed arguments. M10.12 lists the
read-only tools of registry v1 and the tools that must not exist (orders, cash, risk limits, web,
shell, Python, SQL). M10.13 defines the capability object. M10.61 bounds the loop. `spec/SECURITY.md`:
"Tool gateway validates schema, scope, authorization and network destination"; "Validate all
externally supplied structured output"; "Security-relevant failures are auditable events".

## Source requirements

`spec/milestones/M10.md` M10.7-M10.13, M10.16 (hard cap on result size), M10.29 (prompt injection:
nothing the model or a source supplied is trusted), M10.52 (cancel), M10.57 (record the tool registry
version), M10.59 (timeout budgets), M10.61.

## Decision

1. **A restricted JSON Schema validator, not a library.** No JSON Schema package is a declared
   dependency, and a dependency change needs its own decision. The subset a read-only tool needs is
   implemented and tested in full (`tools/schema.py`): objects that must set `additionalProperties`
   false, strings (length, pattern, enum, `uuid`, `date-time`, `date`), integers and numbers
   (bounds), booleans, arrays (items, size, uniqueness), nesting to six levels. **A schema that uses
   anything else is refused at registration** (`oneOf`, `$ref`, `default`, `nullable`, a keyword that
   belongs to another type ...): a rule that is silently ignored validates nothing.
2. **Strict types.** A boolean is not an integer; a number is finite; a uuid is its canonical
   hyphenated form; a date-time has a zone and a `T`; a pattern must match the whole string; an enum
   of integers does not accept `true`. Violations name the path and the rule, **never the value**, and
   a field name the model chose is echoed only if it is a plain `lower_snake_case` name.
3. **Strict argument parsing** (`executor.parse_arguments`): one JSON object, at most 16 KiB and 8
   levels, no duplicate keys, no `NaN`/`Infinity`/overflowing numbers, no trailing text, empty text is
   refused; nothing is repaired or defaulted.
4. **The call path is fixed and fail-closed** (`executor.run_tool_call`): unknown tool; not allowed
   in this turn's mode (`ToolContext.allowed_tools`, which point-in-time mode will use);
   malformed arguments; schema; the user's permissions; the resource authorizer; the run under the
   tool's own timeout; the result must be a JSON object within `max_result_bytes` and its declared
   result schema. Each failure is `TOOL_CALL_REJECTED` with one reason of a closed list
   (`UNKNOWN_TOOL`, `POLICY_VIOLATION`, `MALFORMED_ARGUMENTS`, `SCHEMA_VIOLATION`, `UNAUTHORIZED`,
   `TIMEOUT`, `EXECUTION_ERROR`, `RESULT_TOO_LARGE`, `RESULT_SHAPE`). The tool is never run before
   every earlier check passed. A tool that raises is `EXECUTION_ERROR` and only the exception's
   *type* is kept (the message stays on the server); an authorizer that raises, hangs or returns
   anything but `True` has said no. A result that is too large is rejected, not truncated (a
   truncated result would be a partial claim that looks complete). Cancellation is not swallowed
   (M10.52).
5. **The message the model sees** is exactly `{"error":"TOOL_CALL_REJECTED","reason":...,"details":[...]}`
   with validator paths and rules only. The audit event for a rejection is written by the
   orchestrator, which owns the run; `ToolOutcome` carries the reason, details, duration and size for
   it (the audit event type is added with the orchestrator, not before there is a persistence path).
6. **The registry** (`tools/registry.py`) is versioned. `ToolSpec` refuses: the nine names M10.12
   lists as not present; any tool that is not `READ_ONLY`; a timeout outside 1 ms to 10 s or a result
   cap outside 1 byte to 1 MB; malformed permissions; a schema outside the subset; and **a tool whose
   parameters name a resource (`*_id`, `*_ids`, at any depth) without an `authorize` function**, so
   "may this user see that instrument or filing" cannot be forgotten. `ToolCapability` is M10.13's
   object, with `schema_sha256` **computed** from the canonical schema, never supplied. The registry's
   `fingerprint` hashes version, names, tool versions, risk class, bounds, permissions and schema
   hashes (not prose descriptions), independent of registration order, to be recorded with a run
   (M10.57). `V1_TOOL_NAMES` lists the fifteen tools of registry v1; each is added with its own
   packet and its own tests.
7. **Loop bounds** (`tools/loop_guard.py`): at most 8 rounds, 20 calls and 2 identical calls per
   turn (same tool, same arguments however spaced or ordered; the call id does not count). Going over
   raises `AI_TOOL_LOOP` and a refused round costs nothing; the orchestrator then answers from the
   evidence it has instead of calling the model again.
8. **Not built here:** any real tool (each of the fifteen), the orchestrator that calls the provider,
   feeds tool results back and writes the audit events, and the evidence ledger.

## Alternatives considered

* Adding `jsonschema`. Rejected for now: a new dependency (and its own major-version policy) for a
  subset this small, and a full validator would accept schema features nobody has tested here.
* Repairing near-miss arguments (a string for an integer, a missing optional default). Rejected by
  M10.11: guessed arguments are exactly what must never run.
* Truncating an oversized result. Rejected: the model would reason from a partial result it believes is whole.
* Putting authorization in each tool body. Rejected as the only line: a tool that forgets it would
  work; the registry refuses to register a resource tool without one.

## Consequences

Every tool added later is held to the same contract by construction, and the registry can say
exactly which tools and schemas a run used. The cost is that a tool author must express parameters in
the small schema subset and write an authorizer for every resource tool.

## Security/risk impact

No tool can be registered that writes, trades, browses, executes code or queries SQL; a model naming
any such tool gets `UNKNOWN_TOOL` and nothing runs. No value or field name the model supplied is
echoed into a message the model sees. A failing, slow or hostile tool cannot leak an exception
message, hold the turn past its bound, or return an unbounded result.

## Migration/rollback

No schema change and no new dependency.

## Revisit trigger

A tool needs a schema feature outside the subset (extend the validator with tests, never ignore the
keyword); a library is adopted (replace `schema.py` and keep its tests as the contract); the first
real tool lands (add it to the registry gate and the doctor).

## Verification sources

`spec/milestones/M10.md` M10.9-M10.13, M10.61; `tests/unit/assistant/test_tool_schema.py` (every
accepted and refused schema shape, strict types, formats, bounds at and beyond the edge, paths, no
quoted values), `test_tool_registry.py` (every refusal, the capability and fingerprint),
`test_tool_executor.py` (every parse failure, every step of the path and its order, authorizer
failure modes, timeouts, cancellation, result limits and shapes, nothing echoed), `test_loop_guard.py`
(the bounds at the edge, a refused round costing nothing, call identity).
