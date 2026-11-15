# ADR-0004 --- Opaque cookie sessions

Status: Accepted

Date: 2026-09-13

## Context

M1 needs an authentication mechanism for a private, single-owner
prototype (M1.8, M1.9's "unauthenticated / owner-authenticated"
two-state model) that avoids the well-documented risks of storing
bearer tokens where client-side JavaScript can reach them.

## Source requirements

`spec/milestones/M01.md` M1.8.1 (opaque server-side sessions), M1.8.4
(session token construction), M1.8.5 (cookie policy), M1.49
(ADR-0004).

## Decision

Sessions are opaque, random, server-issued tokens (>=32 CSPRNG bytes,
URL-safe encoded — `core/security.py`'s `generate_session_token()`,
already built), handed to the browser only inside a
`__Host-trading_session` cookie (`Secure`, `HttpOnly`, `SameSite=Strict`,
no `Domain` attribute). The database never stores the raw token —
only `SHA-256(token || optional server pepper)`
(`hash_session_token()`, already built), looked up by that hash on
every request.

## Alternatives considered

- **JWTs (or any bearer token) in `localStorage`/`sessionStorage`** —
  rejected: OWASP's Session Management Cheat Sheet explicitly warns
  that JavaScript/XSS can read Web Storage, and recommends HttpOnly
  secure cookies instead (M1.8.1's own cited reference).
- **Stateless signed JWT cookies** (no DB-side session record) —
  rejected: cannot be revoked instantly. An opaque, DB-backed token
  supports immediate, explicit revocation (`auth_sessions.revoked_at`,
  M1.7.5) — e.g. on logout or an owner-initiated "sign out everywhere"
  — which a self-verifying signed token cannot offer without an
  additional revocation-list mechanism that would reintroduce the same
  server-side state this design already has.
- **Argon2/bcrypt-hashing the session token** for at-rest storage —
  rejected: M1.8.4 is explicit that a slow, salted password KDF is the
  wrong tool for an already-high-entropy random token, since sessions
  need fast, indexed lookup on every request; SHA-256 already gives
  at-rest confidentiality for a token an attacker cannot brute-force
  (it's random, not user-chosen).

## Consequences

Every authenticated request needs one indexed database lookup
(`auth_sessions.session_token_hash`, unique-indexed, M1.7.5) — this
ties session validity to the same PostgreSQL store ADR-0002 already
commits to, rather than enabling fully stateless horizontal scaling.
`core/security.py`'s functions (M1.8.2/M1.8.4) and the login/logout
service that issues and revokes these sessions (`auth/`, M1.8.1) are
built and verified against a real PostgreSQL 18.

## Security/risk impact

Mitigates XSS-based token theft (HttpOnly — JavaScript cannot read the
cookie) and reduces CSRF exposure (`SameSite=Strict` plus a separate
CSRF token, M1.8.5/M1.8.2's `generate_csrf_token()`, already built).
The `__Host-` cookie prefix additionally strengthens host-scoping (no
`Domain` attribute, cookie only sent to the exact host that set it).
An optional server-side pepper (`SessionSettings.pepper`, M1.6.3) adds
defense-in-depth against a stolen database dump but is explicitly
documented as never a substitute for the token's own randomness.

## Migration/rollback

None needed yet — this is the initial and only session mechanism
planned for M1. Revocation is per-session (`revoked_at`), not a
mechanism that needs its own migration path.

## Revisit trigger

If a multi-device/multi-region deployment needs a distributed session
store a single PostgreSQL instance can't serve, or if a requirement
emerges that a single opaque cookie genuinely cannot satisfy (e.g.
cross-origin API consumers that can't hold cookies).

## Verification sources

`spec/milestones/M01.md` M1.8.1, M1.8.4, M1.8.5; OWASP Session
Management Cheat Sheet (cheatsheetseries.owasp.org); already-built and
tested `apps/api/src/trading_platform/core/security.py` and
`apps/api/src/trading_platform/db/models/auth_session.py`.
