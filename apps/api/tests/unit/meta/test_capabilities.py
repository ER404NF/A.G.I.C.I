"""M2.25/M2.37/M2.53: registry entry -> public capability mapping."""

from __future__ import annotations

import pytest

from trading_platform.core.config import _read_dotenv, provider_credentials_present
from trading_platform.data_sources.registry import ProviderRegistry, ProviderRegistryEntry
from trading_platform.meta.capabilities import (
    AI_CAPABILITY,
    AI_CAPABILITY_CONFIGURED,
    ai_capability,
    to_public_capability,
)
from trading_platform.meta.service import CapabilityService


def _entry(**overrides: object) -> ProviderRegistryEntry:
    fields: dict[str, object] = {
        "id": "src",
        "name": "Some Source",
        "asset_classes": ["us_equity"],
        "data_types": ["bar"],
        "cost_tier": "free",
        "trust_class": "TIER_A_PRIMARY_OFFICIAL",
        "auth_type": "none",
        "env_vars": [],
        "production_allowed_for_this_project": True,
        "external_redistribution_allowed": True,
    }
    fields.update(overrides)
    return ProviderRegistryEntry.model_validate(fields)


@pytest.mark.parametrize(
    ("data_types", "category"),
    [
        (["trade", "quote"], "market_data"),
        (["bar"], "market_data"),
        (["filing"], "filings"),
        (["ticker_map"], "filings"),
        (["macro_observation"], "macro"),
        (["yield_curve"], "macro"),
        (["news_event"], "news"),
    ],
)
def test_category_comes_from_data_types(data_types: list[str], category: str) -> None:
    assert to_public_capability(_entry(data_types=data_types), {}).category == category


@pytest.mark.parametrize(
    ("trust", "mode"),
    [
        ("TIER_A_PRIMARY_OFFICIAL", "official"),
        ("TIER_B_LICENSED_VENDOR", "licensed"),
        ("TIER_C_OPEN_AGGREGATOR", "public"),
        ("TIER_D_UNOFFICIAL_RESEARCH", "experimental"),
        ("TIER_E_MANUAL_IMPORT", "manual"),
        ("SOMETHING_ELSE", None),
    ],
)
def test_mode_comes_from_the_trust_tier(trust: str, mode: str | None) -> None:
    assert to_public_capability(_entry(trust_class=trust), {}).mode == mode


def test_a_keyless_enabled_source_is_available() -> None:
    capability = to_public_capability(_entry(), {})
    assert capability.status == "available"
    assert capability.limitations == []


def test_required_credentials_decide_configured_versus_blocked() -> None:
    entry = _entry(auth_type="api_key", env_vars=["SRC_KEY"])
    assert to_public_capability(entry, {"SRC_KEY": True}).status == "configured"
    missing = to_public_capability(entry, {"SRC_KEY": False})
    assert missing.status == "blocked"
    assert missing.limitations == ["Credentials not configured"]
    assert to_public_capability(entry, {}).status == "blocked"  # unknown name = not present


def test_a_user_agent_declaration_source_asks_for_contact_details_not_credentials() -> None:
    entry = _entry(auth_type="user_agent_declaration", env_vars=["UA_NAME", "UA_EMAIL"])
    capability = to_public_capability(entry, {})
    assert capability.status == "blocked"
    assert capability.limitations == [
        "Contact details for the request User-Agent are not configured"
    ]
    assert to_public_capability(entry, {"UA_NAME": True, "UA_EMAIL": True}).status == "configured"


def test_every_required_variable_must_be_present() -> None:
    entry = _entry(auth_type="header_key_secret", env_vars=["A", "B"])
    assert to_public_capability(entry, {"A": True, "B": False}).status == "blocked"
    assert to_public_capability(entry, {"A": True, "B": True}).status == "configured"


def test_an_optional_key_missing_is_limited_not_blocked() -> None:
    entry = _entry(auth_type="optional_registration_key", env_vars=["OPT"])
    assert to_public_capability(entry, {"OPT": False}).status == "limited"
    assert to_public_capability(entry, {"OPT": True}).status == "configured"


@pytest.mark.parametrize(
    ("overrides", "limitation"),
    [
        ({"enabled": False}, "Disabled in the source registry"),
        (
            {"production_allowed_for_this_project": False},
            "Not authorised for production use in this project",
        ),
        ({"cost_tier": "contract_required"}, "Requires a contract or licence"),
    ],
)
def test_disabled_unauthorised_or_paid_sources_are_blocked(
    overrides: dict[str, object], limitation: str
) -> None:
    capability = to_public_capability(_entry(**overrides), {})
    assert capability.status == "blocked"
    assert limitation in capability.limitations


def test_iex_only_feeds_are_limited_and_say_so() -> None:
    entry = _entry(freshness={"realtime_feed": "IEX_ONLY"})
    capability = to_public_capability(entry, {})
    assert capability.status == "limited"
    assert "IEX feed only, not consolidated" in capability.limitations


def test_unofficial_and_manual_tiers_carry_a_warning_when_usable() -> None:
    capability = to_public_capability(_entry(trust_class="TIER_E_MANUAL_IMPORT"), {})
    assert capability.status == "available"
    assert "Unofficial or manually imported data" in capability.limitations


def test_the_offline_status_is_never_invented_without_health_probes() -> None:
    for auth in ("none", "api_key"):
        entry = _entry(auth_type=auth, env_vars=["K"] if auth != "none" else [])
        assert to_public_capability(entry, {"K": True}).status != "offline"


def test_service_lists_everything_truthfully_with_ai_blocked_and_sorted() -> None:
    registry = ProviderRegistry.from_entries(
        [
            _entry(id="news_a", name="Zeta News", data_types=["news_event"]),
            _entry(id="md_b", name="Beta Bars", data_types=["bar"]),
            _entry(id="off", name="Alpha Off", data_types=["bar"], enabled=False),
        ]
    )
    seen: list[list[str]] = []

    def lookup(names):  # type: ignore[no-untyped-def]
        seen.append(list(names))
        return {n: False for n in names}

    listing = CapabilityService(registry, lookup).list_public_capabilities()

    assert [c.id for c in listing] == [
        "off",
        "md_b",
        "news_a",
        "ai_research",
    ]  # category, then name
    assert next(c for c in listing if c.id == "off").status == "blocked"
    ai = next(c for c in listing if c.category == "ai")
    assert ai == AI_CAPABILITY and ai.status == "blocked"
    assert seen == [[]]  # one batched lookup


def test_free_text_and_secret_looking_fields_are_never_copied() -> None:
    canary = "CANARY-do-not-leak-7f3a"
    entry = _entry(
        notes=[canary],
        docs=[f"https://example.test/{canary}"],
        base_urls={"rest": f"https://x.test/?key={canary}"},
        limits={"per_minute": 5},
    )
    dumped = to_public_capability(entry, {}).model_dump_json()
    assert canary not in dumped
    assert "https://" not in dumped
    assert "env_vars" not in dumped


def test_provider_credentials_present_returns_only_booleans(monkeypatch, tmp_path) -> None:
    secret = "sk-very-secret-value"
    monkeypatch.setenv("TP_TEST_PRESENT", secret)
    monkeypatch.setenv("TP_TEST_BLANK", "   ")
    monkeypatch.delenv("TP_TEST_MISSING", raising=False)

    result = provider_credentials_present(["TP_TEST_PRESENT", "TP_TEST_BLANK", "TP_TEST_MISSING"])

    assert result == {"TP_TEST_PRESENT": True, "TP_TEST_BLANK": False, "TP_TEST_MISSING": False}
    assert secret not in repr(result)


def test_dotenv_reader_handles_comments_quotes_and_export(tmp_path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "# comment\n\nPLAIN=value\nQUOTED=\"in quotes\"\nSINGLE='single'\n"
        "export EXPORTED=yes\nEMPTY=\nno_equals_line\n",
        encoding="utf-8",
    )
    assert _read_dotenv(env) == {
        "PLAIN": "value",
        "QUOTED": "in quotes",
        "SINGLE": "single",
        "EXPORTED": "yes",
        "EMPTY": "",
    }
    assert _read_dotenv(tmp_path / "missing.env") == {}


def test_the_ai_entry_is_blocked_until_a_model_is_configured() -> None:
    assert ai_capability(configured=False) is AI_CAPABILITY
    assert (AI_CAPABILITY.status, AI_CAPABILITY.limitations) == ("blocked", ["Not connected yet"])


def test_a_configured_model_is_configured_not_available_and_says_nothing_was_verified() -> None:
    entry = ai_capability(configured=True)
    assert entry is AI_CAPABILITY_CONFIGURED
    assert entry.status == "configured"  # a key is present: that is all that is known
    assert entry.status != "available" and entry.mode is None
    assert "no connection has been verified" in entry.limitations[0]
    assert (entry.id, entry.display_name, entry.category) == ("ai_research", "AI research", "ai")


def test_the_two_ai_entries_differ_only_in_what_is_known() -> None:
    blocked = AI_CAPABILITY.model_dump()
    configured = AI_CAPABILITY_CONFIGURED.model_dump()
    assert {k for k in blocked if blocked[k] != configured[k]} == {"status", "limitations"}


def test_the_service_lists_the_ai_entry_that_matches_its_configuration() -> None:
    registry = ProviderRegistry.from_entries(
        [_entry(id="md_a", name="Alpha Bars", data_types=["bar"])]
    )
    off = CapabilityService(registry, lambda names: {}).list_public_capabilities()
    on = CapabilityService(
        registry, lambda names: {}, ai_configured=True
    ).list_public_capabilities()
    assert next(c for c in off if c.category == "ai") == AI_CAPABILITY
    assert next(c for c in on if c.category == "ai") == AI_CAPABILITY_CONFIGURED
