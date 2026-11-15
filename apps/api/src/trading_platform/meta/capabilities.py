"""Registry entry -> public capability mapping (M2.25, M2.37, M2.53).

Pure functions, no I/O. Everything here reads a fixed set of *structured*
registry fields and emits fixed strings; free-text fields (``notes``,
``docs``, ``base_urls``, ``env_vars`` values) are deliberately never copied
into the output, so a secret that ended up in configuration cannot reach
the API response (M2.53's canary test pins this).

Status meanings (M2.37):

* ``available``  - usable without additional user configuration.
* ``configured`` - required credentials/configuration are present.
* ``limited``    - works, with known free-tier/coverage constraints.
* ``blocked``    - needs licensing/authorization/credentials or is
  disabled in the source registry.
* ``offline``    - configured but its health check failed. No health
  probes exist yet, so this mapper never emits it; it stays in the
  contract for the health milestone.
"""

from __future__ import annotations

from collections.abc import Mapping

from trading_platform.data_sources.registry import ProviderRegistryEntry
from trading_platform.meta.models import (
    CapabilityCategory,
    CapabilityMode,
    CapabilityStatus,
    PublicCapability,
)

_MARKET_DATA_TYPES = {"trade", "quote", "bar", "ohlcv"}
_FILINGS_TYPES = {"filing", "filing_discovery", "fundamental_fact", "ticker_map"}
_MACRO_TYPES = {"macro_observation", "yield_curve"}
_NEWS_TYPES = {"news_event"}

_MODE_BY_TRUST_TIER: dict[str, CapabilityMode] = {
    "TIER_A": "official",
    "TIER_B": "licensed",
    "TIER_C": "public",
    "TIER_D": "experimental",
    "TIER_E": "manual",
}

_CATEGORY_ORDER = ["market_data", "filings", "macro", "news", "ai", "broker"]

# The AI model layer is listed explicitly rather than omitted or faked: blocked until a model key is
# configured, and then "configured" (a key is present), which is as much as is known: nothing checks
# that the key works until the first call, and the assistant is a prototype (M10 is not accepted).
AI_CAPABILITY = PublicCapability(
    id="ai_research",
    display_name="AI research",
    category="ai",
    status="blocked",
    mode=None,
    short_description="Research assistant",
    limitations=["Not connected yet"],
)
AI_CAPABILITY_CONFIGURED = AI_CAPABILITY.model_copy(
    update={
        "status": "configured",
        "limitations": ["Prototype: a model key is set but no connection has been verified"],
    }
)


def ai_capability(*, configured: bool) -> PublicCapability:
    return AI_CAPABILITY_CONFIGURED if configured else AI_CAPABILITY


def category_for(entry: ProviderRegistryEntry) -> CapabilityCategory:
    types = set(entry.data_types)
    if types & _MARKET_DATA_TYPES:
        return "market_data"
    if types & _FILINGS_TYPES:
        return "filings"
    if types & _MACRO_TYPES:
        return "macro"
    if types & _NEWS_TYPES:
        return "news"
    return "market_data"


def mode_for(entry: ProviderRegistryEntry) -> CapabilityMode | None:
    tier = entry.trust_class.split("_", 2)[:2]
    return _MODE_BY_TRUST_TIER.get("_".join(tier))


def _credentials_needed(entry: ProviderRegistryEntry) -> bool:
    return bool(entry.env_vars) and entry.auth_type not in {"none"}


def _credentials_optional(entry: ProviderRegistryEntry) -> bool:
    return entry.auth_type.startswith("optional")


def to_public_capability(
    entry: ProviderRegistryEntry, credentials_present: Mapping[str, bool]
) -> PublicCapability:
    """``credentials_present`` maps env-var *name* -> whether a non-empty value
    exists. Only that boolean ever crosses into this module."""

    limitations: list[str] = []
    status: CapabilityStatus

    if not entry.enabled:
        status = "blocked"
        limitations.append("Disabled in the source registry")
    elif not entry.production_allowed_for_this_project:
        status = "blocked"
        limitations.append("Not authorised for production use in this project")
    elif entry.cost_tier != "free":
        status = "blocked"
        limitations.append("Requires a contract or licence")
    elif _credentials_needed(entry):
        all_present = all(credentials_present.get(name, False) for name in entry.env_vars)
        if all_present:
            status = "configured"
        elif _credentials_optional(entry):
            status = "limited"
            limitations.append("Optional key not configured; lower limits apply")
        else:
            status = "blocked"
            limitations.append(
                "Contact details for the request User-Agent are not configured"
                if entry.auth_type == "user_agent_declaration"
                else "Credentials not configured"
            )
    else:
        status = "available"

    if status in {"available", "configured", "limited"} and (
        entry.freshness.get("realtime_feed") == "IEX_ONLY"
    ):
        status = "limited"
        limitations.append("IEX feed only, not consolidated")
    if status in {"available", "configured", "limited"} and entry.trust_class.startswith(
        ("TIER_D", "TIER_E")
    ):
        limitations.append("Unofficial or manually imported data")

    return PublicCapability(
        id=entry.id,
        display_name=entry.name,
        category=category_for(entry),
        status=status,
        mode=mode_for(entry),
        short_description=None,
        limitations=limitations,
    )


def sort_key(capability: PublicCapability) -> tuple[int, str]:
    return _CATEGORY_ORDER.index(capability.category), capability.display_name.lower()
