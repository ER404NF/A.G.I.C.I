"""CapabilityService (M2.53): registry -> sanitized public capabilities."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from trading_platform.data_sources.registry import ProviderRegistry
from trading_platform.meta.capabilities import ai_capability, sort_key, to_public_capability
from trading_platform.meta.models import PublicCapability

CredentialLookup = Callable[[Sequence[str]], dict[str, bool]]


class CapabilityService:
    def __init__(
        self,
        registry: ProviderRegistry,
        credential_lookup: CredentialLookup,
        *,
        ai_configured: bool = False,
    ) -> None:
        self._registry = registry
        self._credential_lookup = credential_lookup
        self._ai_configured = ai_configured

    def list_public_capabilities(self) -> list[PublicCapability]:
        entries = self._registry.list_all()
        names = sorted({name for entry in entries for name in entry.env_vars})
        present = self._credential_lookup(names)
        capabilities = [to_public_capability(entry, present) for entry in entries]
        capabilities.append(ai_capability(configured=self._ai_configured))
        return sorted(capabilities, key=sort_key)
