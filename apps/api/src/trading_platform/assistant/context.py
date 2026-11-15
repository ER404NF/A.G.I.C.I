"""The context budget (M10.30-M10.32): what one request to the model may weigh.

Model capability and application budget are separate (M10.31): even a model that accepts a huge
context is sent at most the budget of the turn's class. Before every request the application
estimates what it is about to send (the policy, the conversation, the question, the tool results,
the tool schemas and the room reserved for the answer) and, if it is over, shrinks it in a fixed
order:

1. the OLDEST conversation history goes first (it is the least related to this question);
2. then the OLDEST tool results are replaced by a short stub that says they were left out (the
   message stays, because every tool call must have its answer), and the evidence ids they carried
   are withdrawn so the model cannot cite what it can no longer see. The results of the LATEST round
   of tool calls are never replaced: they are what the model has just asked for and must answer
   from, and a stub there would only send it back to ask again;
3. if the request still does not fit (the question and the latest results alone are too big) it is
   refused, so the user can narrow the question. Nothing is ever cut in the middle of a tool
   result: a half result would be a partial claim that looks whole.

The estimate has no tokenizer behind it, so it is deliberately pessimistic (three characters a
token, which is worse than prose and about right for JSON of numbers); a real tokenizer for the
chosen model can replace ``estimate_tokens`` without touching anything else.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from trading_platform.assistant.providers.base import ChatMessage, ToolDeclaration

FAST_ANALYSIS = "FAST_ANALYSIS"
DEEP_ANALYSIS = "DEEP_ANALYSIS"
FILING_COMPARE = "FILING_COMPARE"

BUDGET_TOKENS: dict[str, int] = {
    FAST_ANALYSIS: 24_000,
    DEEP_ANALYSIS: 96_000,
    FILING_COMPARE: 128_000,
}
DEFAULT_OUTPUT_TOKENS = 2_000  # room kept for the answer when the request does not say
CHARS_PER_TOKEN = 3
MESSAGE_OVERHEAD_TOKENS = 4
OMITTED_NOTE = "omitted_for_budget"


class ContextTooLarge(Exception):
    """The request cannot be made to fit the budget; the question needs narrowing."""

    def __init__(self, needed: int, budget: int) -> None:
        super().__init__(f"the request needs about {needed} tokens and the budget is {budget}")
        self.needed = needed
        self.budget = budget


def estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


def message_tokens(message: ChatMessage) -> int:
    total = MESSAGE_OVERHEAD_TOKENS + estimate_tokens(message.content or "")
    for call in message.tool_calls:
        total += estimate_tokens(call.name) + estimate_tokens(call.arguments)
    return total


def declaration_tokens(declarations: Sequence[ToolDeclaration]) -> int:
    return sum(
        estimate_tokens(d.name)
        + estimate_tokens(d.description)
        + estimate_tokens(str(d.parameters))
        for d in declarations
    )


def request_tokens(
    messages: Sequence[ChatMessage], tools: Sequence[ToolDeclaration], reserved_output: int
) -> int:
    return sum(map(message_tokens, messages)) + declaration_tokens(tools) + reserved_output


def stub_for(tool: str) -> str:
    """What stands in for a tool result that was left out to fit the budget."""

    note = f'{{"{OMITTED_NOTE}":true}}'
    return f'<external_evidence tool="{tool}" omitted="true">{note}</external_evidence>'


@dataclass(frozen=True)
class Fitted:
    messages: tuple[ChatMessage, ...]
    history_dropped: int  # earlier conversation messages removed
    withdrawn_calls: tuple[str, ...]  # tool call ids whose results became stubs
    tokens: int

    @property
    def trimmed(self) -> bool:
        return bool(self.history_dropped or self.withdrawn_calls)


def fit(
    messages: Sequence[ChatMessage],
    tools: Sequence[ToolDeclaration],
    *,
    budget: int,
    reserved_output: int,
    history: int,
    tool_names: dict[str, str],
) -> Fitted:
    """``messages`` shrunk to fit ``budget`` (see the module docstring), or ``ContextTooLarge``.

    ``history`` is how many earlier conversation messages follow the system message; ``tool_names``
    maps a tool call id to the tool's name, for the stub of a result that is left out."""

    current = list(messages)
    dropped = 0
    withdrawn: list[str] = []
    while (
        request_tokens(current, tools, reserved_output) > budget and history - dropped > 0
    ):  # 1. history, oldest first
        del current[1]
        dropped += 1
    index = 1 + history - dropped  # the user's question
    latest_round = max(  # the assistant message that asked for the results the model answers from
        (i for i, m in enumerate(current) if m.role == "assistant" and m.tool_calls), default=-1
    )
    for position in range(index + 1, latest_round):  # 2. older results, oldest first
        if request_tokens(current, tools, reserved_output) <= budget:
            break
        message = current[position]
        if message.role != "tool" or message.tool_call_id is None:
            continue
        stub = stub_for(tool_names.get(message.tool_call_id, "tool"))
        if message_tokens(message) <= estimate_tokens(stub) + MESSAGE_OVERHEAD_TOKENS:
            continue  # already as small as a stub
        current[position] = ChatMessage("tool", stub, tool_call_id=message.tool_call_id)
        withdrawn.append(message.tool_call_id)
    needed = request_tokens(current, tools, reserved_output)
    if needed > budget:
        raise ContextTooLarge(needed, budget)  # 3. nothing left to give up
    return Fitted(tuple(current), dropped, tuple(withdrawn), needed)
