# Authentication architecture

Source: `spec/milestones/M01.md` M1.8 (Authentication — exact
architecture), M1.9 (Authorization boundary), M1.49 (`ADR-0004`).
M1.3-reserved (repository layout, exact target).

This is a private, single-owner prototype: there is no public
registration (M1.8.1). The owner account is created once, by CLI only.

## Model

```text
Opaque, random, server-issued session token
    -> hashed (SHA-256, optional server-side pepper)
    -> stored as auth_sessions.session_token_hash
    -> raw token handed to the browser only in a __Host- cookie
       (Secure, HttpOnly, SameSite=Strict)
```

The database never stores the raw token — only its hash. The browser
never receives a session-table identifier or a raw hash, only the
opaque cookie value. See `ADR-0004` for the full alternatives-considered
reasoning (JWT/Web Storage and stateless signed cookies were both
rejected).

## What is built

- **Primitives** (`core/security.py`): `hash_password` /
  `verify_password` / `password_needs_rehash` (Argon2id, M1.8.2);
  `generate_session_token` / `hash_session_token` (>=32 CSPRNG bytes,
  SHA-256 + optional pepper, M1.8.4); `derive_csrf_token` /
  `verify_csrf_token`; `hash_client_value` (peppered digest for
  user-agent / IP prefix / IP, never stored raw).
- **Owner creation** (`cli.py`, M1.8.3): `trading-platform create-owner
  --email ...` prompts without echo, enforces an 8-character minimum,
  refuses a second owner unless `--recover`, and audits `owner.created`
  with only the email.
- **Login / logout / me** (`auth/router.py`, `service.py`,
  `repository.py`, M1.8.8):
  - `POST /api/v1/auth/login` - constant-shape 401 for unknown user,
    wrong password or inactive user (a dummy Argon2 verification keeps
    the timing alike); failed logins are rate limited per normalized
    account + coarse client (/24 or /64) with a wider per-client budget,
    never a permanent lockout (M1.22); a stale password hash is
    re-hashed inside the login transaction; a new opaque session is
    created; audit rows are written in the same transaction and never
    contain the password or token.
  - `POST /api/v1/auth/logout` - needs a valid session, a CSRF token
    and an allowed Origin; revokes the row and clears both cookies.
  - `GET /api/v1/auth/me` - identity only (`id`, `email`, `is_owner`).
- **Sessions** (M1.8.6): idle 30 min (sliding), absolute 12 h (never
  extended), configurable; `last_seen_at` is written at most once per
  60 s. Unknown, revoked and inactive-user cases are all a plain
  `AUTH_REQUIRED`; only a genuinely expired session says
  `AUTH_SESSION_EXPIRED`.
- **CSRF** (M1.8.7): the token is *derived*, not stored -
  `HMAC-SHA256("csrf" || pepper, raw session token)` - because
  `auth_sessions` has no CSRF column. It is issued in a script-readable
  `trading_csrf` cookie and echoed by the UI in `X-CSRF-Token`; the
  server recomputes and compares in constant time, and additionally
  checks `Origin` against the configured frontend origin (or the
  server's own).
- **Cookies** (M1.8.5): session cookie `HttpOnly`, `SameSite=Strict`,
  `Path=/`, no `Domain`; `Secure` and the `__Host-` name in production
  (`Settings` refuses the pairing otherwise); development uses
  `trading_session_dev` with `Secure=false`.
- **Authorization boundary** (`auth/dependencies.py`, M1.9):
  `get_current_user`, `require_owner`, `require_csrf`. Business routes
  (the job routes) use `require_owner`; the frontend guard is UX only.
- **WebSocket** (`api/system_ws.py`, M1.14): same session, an Origin
  allow-list, and a read-only liveness re-check on each heartbeat so a
  revoked/expired session closes the socket without a heartbeat
  extending its idle timeout.

## Known limits

- The login rate limiter is in-process (single API process; lost on
  restart) - see `core/rate_limit.py` and M1.22.
- `X-Forwarded-For` is deliberately not trusted; put a reverse proxy in
  front only together with an explicit trusted-proxy setting.
- Lost owner password: `create-owner --recover` (see
  `docs/runbooks/lost-session.md`).
