"""The event taxonomy is the one M9.20 lists, and the vocabularies are closed (M9.19, M9.20)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from trading_platform.news.taxonomy import (
    ALIAS_KINDS,
    CONFIDENCES,
    ENTITY_TYPES,
    EVENT_TYPES,
    LINK_METHODS,
    EventType,
)

SPEC = Path(__file__).resolve().parents[5] / "spec" / "milestones" / "M09.md"


def spec_taxonomy() -> list[str]:
    text = SPEC.read_text(encoding="utf-8")
    section = text.split("## M9.20 Event taxonomy v1", 1)[1].split("Classification priority", 1)[0]
    block = re.search(r"```\s*text\s*\n(.*?)```", section, re.DOTALL)
    assert block is not None, "the taxonomy block moved in the spec"
    return [line.strip() for line in block.group(1).splitlines() if line.strip()]


@pytest.mark.skipif(not SPEC.exists(), reason="the spec directory is not in this checkout")
def test_the_taxonomy_is_exactly_the_list_in_the_spec_and_in_its_order() -> None:
    assert list(EVENT_TYPES) == spec_taxonomy()
    assert len(EVENT_TYPES) == 27 and len(set(EVENT_TYPES)) == 27


def test_a_type_is_a_member_not_a_free_string() -> None:
    assert EventType("REGULATORY_FILING") is EventType.REGULATORY_FILING
    with pytest.raises(ValueError):
        EventType("CENTRAL_BANK_REGULATION")  # an M9.6 example the later explicit list leaves out


def test_the_other_vocabularies_are_closed_and_say_what_they_are() -> None:
    assert CONFIDENCES == ("STRUCTURED_PRIMARY", "REPORTED", "INFERRED")  # categories, no numbers
    assert ENTITY_TYPES == ("ISSUER", "INSTRUMENT")
    # the rungs of M9.19, strongest first
    assert LINK_METHODS == (
        "EXPLICIT_SOURCE_ID",
        "CANONICAL_REGISTRY",
        "ALIAS_REGISTRY",
        "CONTEXT_QUALIFIED_SYMBOL",
        "NER_CANDIDATE",
        "MANUAL_REVIEW",
    )
    assert ALIAS_KINDS == ("LEGAL_NAME", "TRADE_NAME", "FORMER_NAME", "ABBREVIATION")
