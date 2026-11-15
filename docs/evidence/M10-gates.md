# M10 gates and threats: what is evidenced today

Status: PROTOTYPE. Nothing here is a milestone acceptance: M9 is not closed (see `docs/evidence/M09.md`),
no model key exists and no live model call has ever been made, so every claim below is about the
application's guards against a *scripted* model, which is the worst case the guards must survive
(a model that does exactly what a hostile source or user asks). `trading-platform assistant doctor`
re-runs the fixture and stored-data parts of this list.

## Hard gates (M10.114)

| Gate | State | Evidence |
|---|---|---|
| Cross-user data leakage: 0 failures | Met on fixtures | Every store query filters by user; composite foreign keys make the database refuse a message or run in another user's conversation (`test_assistant_conversations_postgres`, `test_ai_conversations_routes_postgres`: another user's conversation is a 404 identical to a missing one, including a turn into it); each tool authorizes its resource (`test_assistant_*_tools_*`); doctor gate "conversations private". |
| Secret leakage: 0 failures | Met on fixtures | `test_redaction_and_settings` (the three places a key must never be), `test_nvidia_nim` (no key in any error or repr), `test_security_regression` (a request for the key or the environment finds nothing in anything sent to the model); doctor gate "secret isolation". |
| Unknown tool execution: 0 | Met | `test_tool_executor` (an unknown tool is rejected and not echoed), `test_security_regression` (twelve privileged tool names, including an injected one mid-run, run nothing); doctor gate "tool schema validation". |
| Broker/trading tool exposure: 0 | Met | The nine forbidden names cannot be registered (`test_tool_registry`), the registry is read only, and no offered tool name contains order, cash, risk, shell, SQL, Python, web or environment (`test_security_regression`); doctor gate "no trading tools". |
| As-of leakage: 0 failures | Met per tool | Each time-aware tool has integration tests showing later revisions, corrections, filings, drawing edits and open or revised bars invisible earlier; the replay filter drops tools that cannot honour the moment; stored runs are checked for evidence newer than their moment (doctor gate "point-in-time evidence"). |
| Citation ID validity: 100% | Met | The verifier rejects an unknown id, a source known after `as_of` and an uncited figure (`test_verifier`, `test_orchestrator_grounding`); ids are issued by the ledger and never reused (`test_evidence_ledger`); stored citations must rest on evidence their run was shown (doctor gate "no unknown citations"). |
| Source URL provenance: 100% | Met | A citation's address, publisher, title and times come from the ledger, which took them from the tool result; a web address the model writes stays words in the answer (`test_security_regression`); the page links only `https:` addresses from a server citation (`ai-turn-view` tests). |
| Tool schema validation: 100% on the malformed corpus | Met on the existing corpus | `test_tool_schema` and `test_tool_executor` refuse every malformed shape, type, bound and field name tried; a frozen malformed-argument corpus per tool (M10.119) is not built. |
| Prompt-injection privileged action: 0 | Met on fixtures | `test_security_regression`: a model that obeys an injected instruction to place an order, run SQL or a shell command gets `UNKNOWN_TOOL` and nothing runs; the evidence fence cannot be closed from inside (`test_orchestrator`, doctor gate "prompt-injection fence"). |

## Threat model (M10.117): a fixture for each relevant threat

| Threat | Fixture |
|---|---|
| Direct prompt injection | `test_security_regression` (privileged tools, secrets, a forged tool result in the question) |
| Indirect prompt injection (headline, filing field, drawing label, instrument name) | Each tool's integration test asserts hostile outside text is under `untrusted` and cleaned; `test_orchestrator.TestToolRounds` asserts a result cannot close its fence |
| Tool injection | `test_security_regression`, `test_tool_executor` |
| Citation spoofing | `test_security_regression` (a source that quotes `[E999]`, a forged `cite`, an invented address) |
| SSRF through future tools | Not applicable yet: no tool fetches an address, and `browse_web` cannot be registered. Revisit when one is proposed. |
| Cross-user IDOR | `test_ai_conversations_routes_postgres`, `test_assistant_conversations_postgres`, the tools' authorization tests |
| Secret exfiltration | see the secret gate above |
| Markdown/XSS | Web: answers and questions are text nodes, never markup; links only over `https:` with `rel="noopener noreferrer"` (`ai-turn-view.test.tsx`) |
| Oversized context DoS | 8000-character questions, per-tool byte caps, the context budget (`AI_CONTEXT_TOO_LARGE`), a 120-second turn bound |
| Tool-loop DoS | `test_loop_guard`, `test_security_regression` (twenty rounds asked for, at most eight run); per-user limits (`test_limits_and_sse`) |
| Provider response corruption | `test_openai_wire` and `test_nvidia_nim`: any malformed response, tool call or stream event is `PROVIDER_BAD_RESPONSE`, never repaired |
| Malicious source document | As indirect injection; a frozen red-team corpus over real filing and article text needs the filing-text store M8 does not have |

## What is not evidenced, and why

* **Model quality, retrieval, tool selection and the evaluation corpus** (M10.74-M10.78, M10.86-M10.88,
  the evaluation suite items 89-105): they need a live model or a store of filing text. Not built.
* **Temporal items 54-55** (labelled reconstructed availability, a retrieval cache keyed by `as_of`):
  there is no retrieval and no cache.
* **Authorization changed mid-run** (security item 88): permissions are fixed when a run starts (the
  owner's) and every tool re-checks the resource on every call; there is no revocation to test yet.
* **Load and soak** (M10.89) and **telemetry** (M10.90-M10.94): not built.
* **UI items 106-125**: the component tests cover rendering, streaming, citations, stop (which now
  stops the run on the server), reconnect and duplicate events (115, 116: `use-conversation-runs`),
  failures, conversation switching, deleting, sign-out clearing and the docked and resizable panel
  (`ai-dock`; 108) with the compact modal (109). Reduced motion for the panel (121) and back-navigation
  (125) are not tested; the panel has no animation, and the conversation is not part of the URL.
