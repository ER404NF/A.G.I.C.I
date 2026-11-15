# Database reset and backup

Source: `spec/milestones/M01.md` M1.36 (Database backup / reset
boundary). Two separate operations, never to be confused with each
other:

```
RESET local development database  -> destructive, disposable
BACKUP owner/auth/application DB  -> preservation operation
```

**Status:** BACKUP and the restore verification were run for real
against a local PostgreSQL 18 using the same `pg_dump -Fc` /
`createdb` / `pg_restore` commands (native client tools rather than
`docker compose exec`, since Docker is not installed in the development
environment): the dump restored into a scratch database with identical
row counts for `users`, `audit_events`, `auth_sessions`, `jobs` and the
same `alembic_version`, then the scratch database was dropped. The
`docker compose ...` wrappers and the destructive RESET path are still
unverified here (no Docker; RESET was deliberately not run against the
only local database).

## RESET — destructive, disposable

Use this to throw away all local data and start from a clean schema.
**Never run this against anything but a local development database.**

Windows/PowerShell (M1.24.3's required explicit script — prompts for
a typed `reset` confirmation before touching anything; `-Yes` skips
the prompt for CI/test environments only):

```powershell
.\scripts\reset-local-db.ps1
```

The equivalent raw steps, for reference (what the script above runs
under the hood):

```bash
# Stop Postgres and delete its data volume entirely.
docker compose down -v

# Start a fresh, empty Postgres container.
docker compose up -d postgres

# Re-apply every migration from scratch.
cd apps/api
uv run alembic upgrade head
```

If you only want to drop and recreate the schema without touching the
container/volume (faster, still destructive):

```bash
docker compose exec postgres psql -U trading_platform -d trading_platform \
  -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
cd apps/api
uv run alembic upgrade head
```

## BACKUP — preservation operation

Dump the whole database using PostgreSQL's native `pg_dump`, in the
custom format (`-Fc`) so it can be restored selectively with
`pg_restore`:

```bash
docker compose exec postgres pg_dump \
  -U trading_platform -d trading_platform -Fc \
  -f /tmp/trading_platform_backup.dump
docker compose cp postgres:/tmp/trading_platform_backup.dump ./backup.dump
```

## Verifying a backup — never trust an untested dump

Per M1.36: **never claim a backup is valid until restore has actually
been tested.** A dump file that was never restored is an unverified
claim, not a backup.

```bash
# Create a separate, throwaway database for the restore test.
docker compose exec postgres createdb -U trading_platform trading_platform_restore_test

# Restore the dump into it.
docker compose cp ./backup.dump postgres:/tmp/backup.dump
docker compose exec postgres pg_restore \
  -U trading_platform -d trading_platform_restore_test /tmp/backup.dump

# Spot-check core, owner/session-independent rows survived the
# round trip (row counts here; adjust once real tables have real data).
docker compose exec postgres psql -U trading_platform -d trading_platform_restore_test \
  -c "SELECT count(*) FROM users; SELECT count(*) FROM audit_events;"

# Clean up the throwaway database once verified.
docker compose exec postgres dropdb -U trading_platform trading_platform_restore_test
```

## References

- `spec/milestones/M01.md` M1.36.
- PostgreSQL `pg_dump`: https://www.postgresql.org/docs/18/app-pgdump.html
- PostgreSQL `pg_restore`: https://www.postgresql.org/docs/18/app-pgrestore.html
