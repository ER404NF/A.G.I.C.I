# Security Policy

This repository is an early-stage, paper-trading-only platform
(see [`README.md`](README.md) and [`docs/PROGRESS.md`](docs/PROGRESS.md)
for current build status). There is no live trading, no public
deployment, and no production data yet — but the same disclosure
process applies regardless of stage.

## Reporting a vulnerability

Please **do not** open a public GitHub issue for a security
vulnerability. Instead, use GitHub's private
[Security Advisories](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing/privately-reporting-a-security-vulnerability)
feature on this repository ("Security" tab -> "Report a vulnerability"),
which opens a private conversation with the maintainer.

Please include, where relevant:

- what you found and why it's a security concern;
- steps to reproduce;
- the affected file(s)/commit;
- your assessment of impact.

## Scope

Given the current build stage (see `docs/PROGRESS.md`), the areas most
worth reporting on are:

- secret handling (`core/config.py`'s secret-file boundary,
  `core/logging.py`'s redaction filter);
- the API's error/CORS/CSRF/security-header behavior
  (`main.py`, `tests/contract/test_m1_security.py`);
- anything that could leak a secret, session token, or password
  through logs, error responses, or the OpenAPI schema.

Broker/live-trading credentials and authority do not exist in this
codebase yet (see `spec/SECURITY.md`'s hard rules for the standing
policy once they do).

## For AI coding agents

`spec/SECURITY.md` is the internal security policy that governs
AI-assisted development on this repository (secret handling, PAPER/LIVE
isolation, stop conditions) — read it before making security-relevant
changes, alongside [`AGENTS.md`](AGENTS.md).
