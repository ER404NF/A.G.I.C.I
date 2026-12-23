"""CapabilityService (M2.53): registry -> sanitized public capabilities."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence

from trading_platform.data_sources.registry import ProviderRegistry
from trading_platform.meta.capabilities import ai_capability, sort_key, to_public_capability
from trading_platform.meta.models import PublicCapability

CredentialLookup = Callable[[Sequence[str]], dict[str, bool]]

# What the installed app really uses. The registry also describes sources that only a checkout run
# from source can use, or that nothing asks yet: naming those to a new user would mislead.
INSTALLED_APP_SOURCES = frozenset({"tiingo", "federal_reserve", "ecb_press"})


class CapabilityService:
    def __init__(
        self,
        registry: ProviderRegistry,
        credential_lookup: CredentialLookup,
        *,
        ai_configured: bool = False,
        installed_app: bool = False,
        switched_off: Collection[str] = (),
    ) -> None:
        self._registry = registry
        self._credential_lookup = credential_lookup
        self._ai_configured = ai_configured
        self._installed_app = installed_app
        self._switched_off = frozenset(switched_off)

    def list_public_capabilities(self) -> list[PublicCapability]:
        entries = [
            entry
            for entry in self._registry.list_all()
            if entry.id not in self._switched_off
            and (not self._installed_app or entry.id in INSTALLED_APP_SOURCES)
        ]
        names = sorted({name for entry in entries for name in entry.env_vars})
        present = self._credential_lookup(names)
        capabilities = [to_public_capability(entry, present) for entry in entries]
        capabilities.append(ai_capability(configured=self._ai_configured))
        return sorted(capabilities, key=sort_key)
