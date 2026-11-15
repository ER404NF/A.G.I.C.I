"""Public capability contract (M2.53).

This is the *only* shape the frontend ever sees for data-source status.
Every field is an explicit allowlist entry: nothing here can carry a URL,
an environment-variable name, a credential, a secret path or a raw
registry model (M2.25, M2.114).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CapabilityCategory = Literal["market_data", "filings", "macro", "news", "ai", "broker"]
CapabilityStatus = Literal["available", "configured", "limited", "blocked", "offline"]
CapabilityMode = Literal["official", "licensed", "public", "manual", "experimental"]


class PublicCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    display_name: str
    category: CapabilityCategory
    status: CapabilityStatus
    mode: CapabilityMode | None = None
    short_description: str | None = None
    limitations: list[str] = Field(default_factory=list)


class CapabilitiesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capabilities: list[PublicCapability]
