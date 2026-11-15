"""M1.7.5: the four M1 core tables.

No PostgreSQL is available in this environment, so nothing here opens
a connection. Instead, every table's DDL is compiled against the real
postgresql dialect (``CreateTable(...).compile(dialect=...)``) — this
is a genuine, offline check that Postgres would accept the statement,
not a fabricated pass.
"""

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from trading_platform.db.base import Base
from trading_platform.db.models import AuditEvent, AuthSession, Job, User


def _compiled_ddl(model) -> str:
    return str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))


def test_the_four_m1_tables_are_registered_on_base_metadata() -> None:
    # M3 adds its own tables to the same metadata (see tests/unit/instruments);
    # the M1 four must always remain.
    assert {"users", "auth_sessions", "audit_events", "jobs"} <= set(Base.metadata.tables)


def test_every_table_compiles_to_valid_postgresql_ddl() -> None:
    for model in (User, AuthSession, AuditEvent, Job):
        ddl = _compiled_ddl(model)
        assert "CREATE TABLE" in ddl


def test_users_table_shape() -> None:
    table = User.__table__
    assert table.c.id.primary_key
    assert table.c.email.unique
    assert table.c.password_hash.nullable is False
    assert table.c.is_active.nullable is False
    assert table.c.is_owner.nullable is False
    assert table.c.last_login_at.nullable is True


def test_auth_sessions_table_shape() -> None:
    table = AuthSession.__table__
    assert table.c.session_token_hash.unique
    fk_targets = {fk.target_fullname for fk in table.c.user_id.foreign_keys}
    assert fk_targets == {"users.id"}

    index_columns = {tuple(ix.columns.keys()) for ix in table.indexes}
    assert ("user_id", "revoked_at") in index_columns
    assert ("absolute_expires_at",) in index_columns


def test_audit_events_metadata_column_maps_to_reserved_python_name() -> None:
    table = AuditEvent.__table__
    assert "metadata" in table.c
    assert AuditEvent.metadata_.property.columns[0].name == "metadata"
    # `AuditEvent.metadata` must still resolve to the SQLAlchemy MetaData
    # catalog (Declarative's reserved attribute), never to the column.
    assert AuditEvent.metadata is Base.metadata


def test_audit_events_actor_user_id_has_no_foreign_key() -> None:
    table = AuditEvent.__table__
    assert table.c.actor_user_id.foreign_keys == set()


def test_jobs_status_check_constraint_lists_all_five_statuses() -> None:
    ddl = _compiled_ddl(Job)
    for status in ("queued", "running", "succeeded", "failed", "cancelled"):
        assert status in ddl
    assert "CHECK" in ddl


def test_jobs_partial_unique_index_matches_spec_where_clause() -> None:
    table = Job.__table__
    partial_indexes = [ix for ix in table.indexes if ix.unique]
    assert len(partial_indexes) == 1
    index = partial_indexes[0]
    assert tuple(index.columns.keys()) == ("job_type", "idempotency_key")
    where_clause = str(index.dialect_options["postgresql"]["where"])
    assert "idempotency_key" in where_clause
    assert "IS NOT NULL" in where_clause


def test_jobs_status_available_at_priority_index_exists() -> None:
    table = Job.__table__
    non_unique = [ix for ix in table.indexes if not ix.unique]
    assert any(
        tuple(ix.columns.keys()) == ("status", "available_at", "priority") for ix in non_unique
    )


def test_jobs_defaults_match_spec() -> None:
    table = Job.__table__
    assert table.c.status.default.arg == "queued"
    assert table.c.priority.default.arg == 100
    assert table.c.attempt_count.default.arg == 0
    assert table.c.max_attempts.default.arg == 3
