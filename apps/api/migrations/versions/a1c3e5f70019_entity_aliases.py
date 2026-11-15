"""entity aliases and the ALIAS_REGISTRY link method

Revision ID: a1c3e5f70019
Revises: a1c3e5f70018
Create Date: 2026-10-19 09:37:08.703741

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f70019"
down_revision: str | None = "a1c3e5f70018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_METHODS = (
    "method IN ('EXPLICIT_SOURCE_ID', 'CANONICAL_REGISTRY', 'CONTEXT_QUALIFIED_SYMBOL',"
    " 'NER_CANDIDATE', 'MANUAL_REVIEW')"
)
NEW_METHODS = (
    "method IN ('EXPLICIT_SOURCE_ID', 'CANONICAL_REGISTRY', 'ALIAS_REGISTRY',"
    " 'CONTEXT_QUALIFIED_SYMBOL', 'NER_CANDIDATE', 'MANUAL_REVIEW')"
)


def upgrade() -> None:
    op.create_table(
        "entity_aliases",
        sa.Column("alias_id", sa.Uuid(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("issuer_id", sa.Uuid(), nullable=True),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("normalized_alias", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("ambiguous", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(entity_type = 'ISSUER') = (issuer_id IS NOT NULL) "
            "AND (entity_type = 'INSTRUMENT') = (instrument_id IS NOT NULL)",
            name=op.f("ck_entity_aliases_one_entity"),
        ),
        sa.CheckConstraint(
            "btrim(alias) <> '' AND btrim(normalized_alias) <> ''",
            name=op.f("ck_entity_aliases_has_text"),
        ),
        sa.CheckConstraint("btrim(basis) <> ''", name=op.f("ck_entity_aliases_has_basis")),
        sa.CheckConstraint(
            "entity_type IN ('ISSUER', 'INSTRUMENT')", name=op.f("ck_entity_aliases_entity_type")
        ),
        sa.CheckConstraint(
            "kind IN ('LEGAL_NAME', 'TRADE_NAME', 'FORMER_NAME', 'ABBREVIATION')",
            name=op.f("ck_entity_aliases_kind"),
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name=op.f("ck_entity_aliases_valid_range")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.instrument_id"],
            name=op.f("fk_entity_aliases_instrument_id_instruments"),
        ),
        sa.ForeignKeyConstraint(
            ["issuer_id"], ["issuers.issuer_id"], name=op.f("fk_entity_aliases_issuer_id_issuers")
        ),
        sa.PrimaryKeyConstraint("alias_id", name=op.f("pk_entity_aliases")),
    )
    op.create_index(
        "ix_entity_aliases_normalized", "entity_aliases", ["normalized_alias"], unique=False
    )
    op.create_index(
        "uq_entity_aliases_name",
        "entity_aliases",
        [
            "normalized_alias",
            "entity_type",
            sa.literal_column("coalesce(issuer_id, instrument_id)"),
            "valid_from",
        ],
        unique=True,
    )
    # a name found in an event's text is a new rung of the M9.19 ladder, so the closed list of link
    # methods grows by one; every existing row keeps a method that is still in the list
    op.drop_constraint(op.f("ck_event_entity_links_method"), "event_entity_links", type_="check")
    op.create_check_constraint(
        op.f("ck_event_entity_links_method"), "event_entity_links", NEW_METHODS
    )


def downgrade() -> None:
    # links made by the alias rung cannot stay under the narrower list; they are removed, and a
    # downgrade is the only thing that removes a link
    op.execute(sa.text("DELETE FROM event_entity_links WHERE method = 'ALIAS_REGISTRY'"))
    op.drop_constraint(op.f("ck_event_entity_links_method"), "event_entity_links", type_="check")
    op.create_check_constraint(
        op.f("ck_event_entity_links_method"), "event_entity_links", OLD_METHODS
    )
    op.drop_index("uq_entity_aliases_name", table_name="entity_aliases")
    op.drop_index("ix_entity_aliases_normalized", table_name="entity_aliases")
    op.drop_table("entity_aliases")
