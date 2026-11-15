"""Run a real tool result through the evidence ledger, as the orchestrator does."""

from __future__ import annotations

import json
from typing import Any

from trading_platform.assistant.evidence import EvidenceLedger
from trading_platform.assistant.tools.citable import EXTRACTORS


def tagged(tool: str, outcome: Any) -> tuple[dict[str, Any], EvidenceLedger]:
    """The result with its cite ids, and the ledger that learned what they stand for."""

    assert outcome.ok, (outcome.reason, outcome.details)
    ledger = EvidenceLedger(EXTRACTORS)
    return json.loads(ledger.tag(tool, "c1", outcome.content)), ledger
