"""M0.41 Provenance requirements for AI.

Distinct from `provenance.py`'s `DataResponse`/`Provenance` (M0.30's
internal-API envelope): this is the citation metadata attached to a chunk
of context handed to an AI component, so it can always answer "where did
this number come from?" without recomputing provenance. Different
purpose, different (though overlapping) fields — kept as a separate
model rather than reusing M0.30's envelope for a shape it wasn't
designed for.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AiContextProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_url: str | None = None
    trust_class: str
    published_at: datetime | None = None
    first_seen_at: datetime
    retrieved_at: datetime
    point_in_time_safe: bool
