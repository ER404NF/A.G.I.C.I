# secrets/

Local secret files:

- `postgres_password` (required) — referenced by `POSTGRES_PASSWORD_FILE`
  in `.env.example`; the process refuses to start without it (M1.6.2).
- `session_pepper` (optional) — an extra server-side secret mixed into
  session handling, never a substitute for random session IDs (M1.6.3).
  Its absence is not an error.

This directory is gitignored except this README — never commit a real
secret here. Generate secret material with a cryptographically secure
source, e.g. Python's `secrets` module (M1.6.3).
