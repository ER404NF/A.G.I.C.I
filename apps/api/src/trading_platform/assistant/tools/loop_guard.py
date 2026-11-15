"""Bounds on the tool loop (M10.61): a model that keeps asking is stopped, not obeyed forever.

Per turn: at most ``MAX_ROUNDS`` rounds of tool calls, ``MAX_CALLS`` calls in all, and the same call
(the same tool with the same arguments) at most ``MAX_IDENTICAL`` times. Going over any of them
raises ``ToolLoopExceeded`` (``AI_TOOL_LOOP``); the orchestrator then answers from the evidence it
already has instead of calling the model again.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from trading_platform.assistant.providers.base import ToolCall

MAX_ROUNDS = 8
MAX_CALLS = 20
MAX_IDENTICAL = 2
CODE = "AI_TOOL_LOOP"


class ToolLoopExceeded(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(f"{CODE}: {reason}")
        self.code = CODE
        self.reason = reason


def call_key(call: ToolCall) -> str:
    """Two calls are the same if they name the same tool with the same arguments, however spaced."""

    try:
        arguments = json.dumps(json.loads(call.arguments), sort_keys=True, separators=(",", ":"))
    except ValueError:
        arguments = call.arguments
    return hashlib.sha256(f"{call.name}\x00{arguments}".encode()).hexdigest()


@dataclass
class LoopGuard:
    max_rounds: int = MAX_ROUNDS
    max_calls: int = MAX_CALLS
    max_identical: int = MAX_IDENTICAL
    rounds: int = 0
    calls: int = 0
    _seen: dict[str, int] = field(default_factory=dict)

    def start_round(self, calls: tuple[ToolCall, ...]) -> None:
        """Account for a round of calls the model asked for; raise if any bound is crossed."""

        if self.rounds + 1 > self.max_rounds:
            raise ToolLoopExceeded(f"more than {self.max_rounds} rounds of tool calls")
        if self.calls + len(calls) > self.max_calls:
            raise ToolLoopExceeded(f"more than {self.max_calls} tool calls in a turn")
        tally = dict(self._seen)
        for call in calls:
            key = call_key(call)
            tally[key] = tally.get(key, 0) + 1
            if tally[key] > self.max_identical:
                raise ToolLoopExceeded(
                    f"the same call was made more than {self.max_identical} times"
                )
        self.rounds += 1
        self.calls += len(calls)
        self._seen = tally
