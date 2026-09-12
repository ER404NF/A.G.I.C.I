# SECURITY

Baseline: use the final NIST SSDF 1.1 as the secure-development
reference; the researched SSDF 1.2 material is draft and must not be
represented as final.

## Hard rules

-   No secrets in source control, logs, prompts, fixtures or
    screenshots.
-   Separate PAPER and LIVE credentials.
-   AI tools never receive broker secrets or direct execution authority.
-   Tool gateway validates schema, scope, authorization and network
    destination.
-   Deny arbitrary outbound requests from high-authority components.
-   Validate all externally supplied structured output.
-   Treat news/web/provider content as untrusted input.
-   Add prompt-injection tests for research-agent tools.
-   Dependency and container versions must be locked.
-   Main branch changes require tests/review once repository hosting is
    configured.
-   Security-relevant failures are auditable events.

## Stop conditions

Stop implementation and mark BLOCKED if a task requires: - an
undocumented external API; - storing a secret in code; - bypassing risk
authorization; - granting the research AI direct broker execution; -
weakening PAPER/LIVE isolation; - disabling tests to pass a gate.
