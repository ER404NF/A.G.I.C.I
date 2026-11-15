"""M1.7.2/M1.7.5: the shared declarative base and its naming convention."""

from sqlalchemy.orm import DeclarativeBase

from trading_platform.db.base import NAMING_CONVENTION, Base


def test_base_is_a_declarative_base() -> None:
    assert issubclass(Base, DeclarativeBase)


def test_base_metadata_uses_the_shared_naming_convention() -> None:
    assert Base.metadata.naming_convention == NAMING_CONVENTION


def test_naming_convention_covers_every_constraint_kind() -> None:
    assert set(NAMING_CONVENTION) == {"ix", "uq", "ck", "fk", "pk"}
