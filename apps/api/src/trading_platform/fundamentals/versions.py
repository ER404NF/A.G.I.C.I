"""Which normalization is the current one (M8.76, M8.77).

Normalized facts are immutable and their ids include the mapping version, so reprocessing under a
new mapping adds rows next to the old ones instead of rewriting anything, and the old run stays
auditable. What readers see is "the newest run": an issuer's CURRENT mapping version is the one its
most recent ``normalization_runs`` row recorded. Reads filter to it, supersession is computed within
it, and an issuer that has never been normalized has no current version and therefore no facts.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ScalarSelect, select

from trading_platform.fundamentals.models import NormalizationRunRow


def current_mapping_version(issuer_id: uuid.UUID) -> ScalarSelect[str]:
    return (
        select(NormalizationRunRow.mapping_version)
        .where(NormalizationRunRow.issuer_id == issuer_id)
        .order_by(NormalizationRunRow.started_at.desc(), NormalizationRunRow.run_id.desc())
        .limit(1)
        .scalar_subquery()
    )
