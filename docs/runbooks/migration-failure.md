# Migration failure recovery

Source: `spec/milestones/M01.md` M1.7.4 (Migration source of truth)
and M1.37 (Migration safety rules).

**Status: documented, not yet exercised against a real database.**
No PostgreSQL is available in this development environment (Docker
isn't installed — see `compose.yaml`'s "NOT VERIFIED" note), and no
migration has ever been applied here. This runbook follows Alembic's
own documented transaction behavior; treat it as a starting point to
verify for real once Docker/PostgreSQL exists, not as pre-tested fact.

## What normally happens when a migration fails

Alembic wraps each migration script in its own database transaction
by default (`migrations/env.py`'s `context.begin_transaction()`, both
in online and offline mode). If `upgrade()` raises partway through, the
whole transaction rolls back — the database is left at the *previous*
revision, not in some half-applied state, and `alembic_version` is
unchanged.

**The real danger case**: a migration containing DDL that PostgreSQL
cannot run inside a transaction at all (e.g. `CREATE INDEX
CONCURRENTLY`). Such a statement can leave an invalid index behind
even though the surrounding migration "failed," because it was never
actually transactional. The one migration that exists today
(`migrations/versions/d0c468fe56d4_initial_schema.py`, M1.7.4) uses
only plain `CREATE TABLE`/`CREATE INDEX` — no non-transactional
statement — confirmed by reading its own offline-mode SQL output. Any
future migration using a non-transactional statement must call it out
explicitly in its own docstring and in the PR/commit that adds it.

## Diagnosis

```bash
cd apps/api
uv run alembic current    # what the DB thinks its revision is
uv run alembic history    # the full local revision graph
```

Compare `alembic current`'s output to the revision your code expects
(the migration you just tried to apply). If they match the
*previous* revision, the failed migration rolled back cleanly — the
common case. If they don't match anything in `alembic history`
at all, something more unusual happened (e.g. `alembic_version` was
hand-edited) and needs manual inspection before touching the schema
further.

Also check the database server's own logs for the actual SQL error
that caused the failure — Alembic surfaces the exception, but the
underlying `psycopg`/PostgreSQL error message usually names the exact
constraint/statement that failed.

## Recovery

1. **Do not edit an already-applied, already-shared migration file.**
   Per M1.37's expand → migrate/backfill → contract discipline: if the
   migration was wrong, write a *new* corrective migration. Editing a
   migration another environment (or teammate, or CI run) may have
   already applied creates drift between what the file says and what
   some databases actually have.
2. If the failure was transactional (the common case): fix the
   underlying migration script, then re-run
   `uv run alembic upgrade head`. Nothing further is needed — the
   rollback already undid the partial attempt.
3. If a non-transactional statement left real partial state (the
   dangerous case): manually inspect and, if needed, manually undo the
   partial change (e.g. `DROP INDEX` an invalid concurrently-created
   index) before re-running. This is exactly why M1.37 requires
   verifying counts/checksums after any backfill step, not just
   trusting the migration "succeeded."
4. If `alembic_version` itself is wrong (rare, usually from manual
   intervention): `uv run alembic stamp <revision>` sets it directly
   without running any migration — use only when you have manually
   confirmed the schema actually matches that revision.

## References

- `spec/milestones/M01.md` M1.7.4, M1.37.
- Alembic transactional DDL:
  https://alembic.sqlalchemy.org/en/latest/api/runtime.html
- `docs/runbooks/database-reset.md` — if recovery isn't worth the
  effort in a disposable local dev database, resetting from scratch
  is simpler than debugging a partial migration.
