# Runbook: a tool fails or is rejected

A tool call can fail in three ways, all recorded in `ai_tool_calls` (`ok`, `reason`, `details`):

* **Rejected before it ran** (`TOOL_CALL_REJECTED` with one reason from a closed list: `UNKNOWN_TOOL`,
  `POLICY_VIOLATION`, `MALFORMED_ARGUMENTS`, `SCHEMA_VIOLATION`, `UNAUTHORIZED`). The tool never ran. The
  model saw only the reason, never the offending value. A stream of `SCHEMA_VIOLATION` from one tool
  means its schema and the model's habits disagree: fix the description, never loosen the validator.
* **Failed while running** (`TIMEOUT`, `EXECUTION_ERROR`, `RESULT_TOO_LARGE`, `RESULT_SHAPE`). The model saw
  a generic failure; an exception's message is deliberately not kept anywhere the model or the audit can
  reach it, so reproduce with the tool's integration test rather than looking for a stack trace.
* **Ran but returned nothing useful** (for example `NO_ISSUER_LINKED`, `SEVERAL_ISSUERS`, an empty
  window, `TAINTED_INPUT_GAP`). These are answers, not failures: the model is told, and must say so.

## Steps

1. Find the run: `ai_runs.run_id` is in the log line for the turn; the calls are in `ai_tool_calls`.
2. Reproduce with the tool's own integration test (`tests/integration/test_assistant_*_postgres.py`)
   against the same data.
3. A tool must stay read-only, bounded and point-in-time. Fix inside those lines; never add a tool that
   writes (the forbidden names are enforced at registration).
