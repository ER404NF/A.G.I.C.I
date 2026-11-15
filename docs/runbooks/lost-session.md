# Lost session / lost password

Source: `spec/milestones/M01.md` M1.3 (repository layout reserves this
file), M1.8 (authentication), M1.22 (rate limiting). Architecture:
[`docs/architecture/auth.md`](../architecture/auth.md).

There is one owner and no public registration or "forgot password" page.
Everything below is done at the command line, against the database.

## 1. "Session expired" / bounced to /login

Sessions expire after 30 minutes idle or 12 hours absolute (both
configurable: `SESSION_IDLE_TTL_SECONDS`, `SESSION_ABSOLUTE_TTL_SECONDS`).
Just sign in again. The API answers `AUTH_SESSION_EXPIRED` (401) for an
expired session and plain `AUTH_REQUIRED` for anything else.

## 2. I forgot the owner password

Run the recovery command with the **same email**:

```bash
cd apps/api
uv run trading-platform create-owner --email you@example.com --recover
```

For an existing account this resets the password, makes sure it is an
active owner, **revokes every session it had**, and writes an
`owner.recovered` audit event (email only, never the password). With a
*different* email, `--recover` creates an additional owner instead.

Without `--recover` the command refuses when an owner already exists.

## 3. I want to sign everyone out (lost device, suspected leak)

Revoking rows is enough — the session cookie is only a lookup key:

```bash
psql -h 127.0.0.1 -U trading_platform -d trading_platform \
  -c "UPDATE auth_sessions SET revoked_at = now() WHERE revoked_at IS NULL;"
```

Open WebSocket connections close at their next heartbeat
(`WS_HEARTBEAT_INTERVAL_SECONDS`). If the pepper may have leaked
(`secrets/session_pepper`), rotating it also invalidates every session,
because token hashes are peppered.

## 4. Login says "Too many failed login attempts" (429)

The limiter allows `LOGIN_RATE_LIMIT_MAX_ATTEMPTS` failures per
`LOGIN_RATE_LIMIT_WINDOW_SECONDS` (default 5 per 5 minutes) per account and
client network. Attempts age out on their own — nothing is ever locked
permanently — so wait for `retry_after_seconds` from the response, or
restart the API process (the limiter is in memory).

## 5. Login works but logout / job submit fail with 403 `CSRF_INVALID`

- The browser's `Origin` must match `APP_FRONTEND_ORIGIN` (default
  `http://127.0.0.1:5173`, where Vite binds) or the API's own origin.
  Opening the app as `http://localhost:5173` while the setting says
  `127.0.0.1` is enough to trigger it.
- Otherwise the `trading_csrf` cookie is missing/stale: sign out and in
  again (the CSRF value is derived from the session token).

## 6. Login succeeds but the browser keeps sending me back to /login

Over plain HTTP the production cookie (`__Host-trading_session`, `Secure`)
is rejected by browsers. For local development set in `.env`:

```text
SESSION_COOKIE_NAME=trading_session_dev
SESSION_COOKIE_SECURE=false
```

`Settings` refuses `__Host-` together with `Secure=false` on purpose, and
refuses `Secure=false` when `APP_ENV=production`.

## What is recorded

`login.failed` / `login.succeeded` / `logout` / `csrf.rejected` /
`owner.created` / `owner.recovered` audit rows (table `audit_events`)
carry reason codes and the email for owner events — never a password, a
raw token, or a raw IP (only a peppered hash).
