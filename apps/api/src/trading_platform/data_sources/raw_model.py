"""Shared base for raw provider response models (M0.46 failure-modes table:
"Unknown provider response field -> Store raw payload, fail mapper test,
do not guess"). `extra="forbid"` makes an unexpected upstream field a
loud validation failure instead of silent, unnoticed data loss — the
model can then be revised deliberately rather than the new field being
guessed at or dropped.

Distinct from `contracts.CanonicalModel` (same `extra="forbid"`
mechanism, different purpose): that one guards the platform's own
canonical schema against convenience-field creep; this one guards
against upstream *providers* changing their response shape unnoticed.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, ValidationError

#: For payloads whose exact types are part of the contract: a number sent as text, or text sent as a
#: number, is drift and is refused instead of quietly converted (pydantic's default).
STRICT_PROVIDER_CONFIG = ConfigDict(extra="forbid", strict=True)


class RawProviderModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProviderSchemaDrift(ValueError):
    """A provider payload no longer matches the model of it (M0.46: do not guess).

    The message names the provider, the document and the FIELD PATHS that failed with the reason,
    never the values: a payload can carry a credential or personal data, and a log line or an API
    error must not. The raw payload is kept by whoever fetched it (the response cache keeps the
    bytes), so the model can be revised deliberately and the document re-read.
    """

    def __init__(self, provider: str, document: str, error: ValidationError) -> None:
        self.provider = provider
        self.document = document
        self.problems = tuple(
            (".".join(str(part) for part in item["loc"]), item["type"]) for item in error.errors()
        )
        shown = "; ".join(f"{path or '<root>'}: {kind}" for path, kind in self.problems[:5])
        more = len(self.problems) - 5
        suffix = f" (+{more} more)" if more > 0 else ""
        super().__init__(f"{provider} {document} does not match its model: {shown}{suffix}")
