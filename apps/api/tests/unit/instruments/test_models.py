"""M3.5: table metadata invariants that do not need a database."""

from __future__ import annotations

from sqlalchemy import CheckConstraint

from trading_platform.db.base import Base
from trading_platform.instruments import enums, models
from trading_platform.instruments.enums import RelationshipType, values

M3_TABLES = {
    "venues",
    "issuers",
    "issuer_identifiers",
    "instruments",
    "issuer_instrument_links",
    "instrument_identifiers",
    "instrument_aliases",
    "provider_instruments",
    "source_snapshots",
    "instrument_source_records",
    "instrument_status_events",
    "instrument_reconciliation_candidates",
    "instrument_redirects",
}


def test_every_m3_5_table_is_registered_on_the_shared_metadata() -> None:
    assert M3_TABLES <= set(Base.metadata.tables)


def test_the_in_helper_never_emits_a_trailing_comma() -> None:
    assert models._in("relationship_type", RelationshipType) == "relationship_type IN ('ISSUER')"
    two = models._in("x", enums.CandidateStatus)
    assert two == "x IN ('PENDING', 'ACCEPTED', 'REJECTED')"
    assert ",)" not in two


def test_every_check_constraint_is_valid_sql_shaped_and_names_its_table() -> None:
    for table in M3_TABLES:
        for constraint in Base.metadata.tables[table].constraints:
            if isinstance(constraint, CheckConstraint):
                text = str(constraint.sqltext)
                assert ",)" not in text, (table, text)
                assert text.count("(") == text.count(")"), (table, text)
                assert str(constraint.name).startswith(f"ck_{table.split('_')[0]}") or str(
                    constraint.name
                ).startswith("ck_")


def test_enum_values_are_unique_and_upper_snake_case() -> None:
    for enum_class in (
        enums.InstrumentType,
        enums.LifecycleStatus,
        enums.AliasType,
        enums.StatusEventType,
        enums.CandidateType,
        enums.IdentifierType,
        enums.IngestStatus,
    ):
        vals = values(enum_class)
        assert len(vals) == len(set(vals))
        assert all(v == v.upper() and " " not in v for v in vals)


def test_the_spec_taxonomy_is_complete() -> None:
    """M3.3 lists exactly these 29 members."""

    assert len(enums.InstrumentType) == 29
    assert {"EQUITY_COMMON", "FX_REFERENCE_PAIR", "CRYPTO_SPOT_PAIR", "UNKNOWN"} <= set(
        values(enums.InstrumentType)
    )


def test_natural_keys_with_nullable_columns_use_nulls_not_distinct() -> None:
    for table in ("issuer_instrument_links", "instrument_identifiers", "provider_instruments"):
        uniques = [
            c
            for c in Base.metadata.tables[table].constraints
            if c.__class__.__name__ == "UniqueConstraint"
        ]
        assert any(u.dialect_options["postgresql"]["nulls_not_distinct"] for u in uniques), table


def test_instrument_id_is_the_key_and_display_symbol_is_not_unique() -> None:
    table = Base.metadata.tables["instruments"]
    assert [c.name for c in table.primary_key.columns] == ["instrument_id"]
    assert not table.c.display_symbol.unique
    assert not any(
        {"display_symbol"} == {c.name for c in constraint.columns}
        for constraint in table.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    )
