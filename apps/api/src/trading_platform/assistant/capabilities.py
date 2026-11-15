"""Finding out what a model can really do (M10.56): capabilities are tested, never inferred.

``probe_capabilities`` asks a provider the smallest questions that settle each claim and records
``checked_at`` only for what it actually ran. A capability that was not demonstrated is False with a
note saying why, never True on the strength of the model's name or of a catalogue entry.

Support for tool calling is shown the only way it can be: the model is offered one tool and told to
call it, and the call that comes back has to name that tool and carry arguments that are valid JSON
for its schema. A model that answers in prose, calls something else, or sends malformed arguments
does not support tool calling for this application's purposes.
"""

from __future__ import annotations

import json

from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMProvider,
    LLMRequest,
    ModelCapabilities,
    ProviderError,
    ProviderErrorCode,
    ToolCall,
    ToolDeclaration,
)
from trading_platform.assistant.providers.openai_wire import StreamAssembler
from trading_platform.core.clock import Clock, SystemClock

_ECHO = ToolDeclaration(
    name="echo",
    description="Return the given text. Call this tool with the text 'ping'.",
    parameters={
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    },
)
_FATAL = frozenset({ProviderErrorCode.UNCONFIGURED, ProviderErrorCode.AUTH})


async def probe_capabilities(
    provider: LLMProvider, model: str, *, clock: Clock | None = None
) -> ModelCapabilities:
    """Run the probes against ``provider``. An unconfigured or rejected credential is raised (no
    capability can be tested without one); any other failure only fails the capability it hit."""

    declared = await provider.list_capabilities()
    notes: list[str] = []
    streaming = False
    tool_calling = False

    ask = LLMRequest(
        model=model,
        messages=(ChatMessage("user", "Reply with the single word: ok"),),
        max_tokens=16,
    )
    try:
        reply = await provider.chat(ask)
        if not (reply.content or "").strip():
            notes.append("a plain request returned no text")
    except ProviderError as exc:
        if exc.code in _FATAL:
            raise
        notes.append(f"a plain request failed ({exc.code})")

    try:
        assembler = StreamAssembler(model)
        pieces = 0
        async for chunk in provider.stream(ask):
            assembler.add(chunk)
            if chunk.content:
                pieces += 1
        assembler.result()
        streaming = pieces > 0
        if not streaming:
            notes.append("the stream carried no text")
    except ProviderError as exc:
        if exc.code in _FATAL:
            raise
        notes.append(f"streaming failed ({exc.code})")

    tool_request = LLMRequest(
        model=model,
        messages=(ChatMessage("user", "Call the echo tool with the text ping."),),
        tools=(_ECHO,),
        max_tokens=64,
    )
    try:
        answer = await provider.chat(tool_request)
        tool_calling = _is_valid_echo_call(answer.tool_calls)
        if not tool_calling:
            notes.append("the model did not make a valid call to the offered tool")
    except ProviderError as exc:
        if exc.code in _FATAL:
            raise
        notes.append(f"tool calling failed ({exc.code})")

    notes.append("structured output, multimodal input and reasoning controls were not probed")
    return ModelCapabilities(
        provider=provider.name,
        model_id=model,
        context_limit=declared.context_limit,
        streaming=streaming,
        tool_calling=tool_calling,
        structured_output=False,
        multimodal=False,
        reasoning_controls=False,
        checked_at=(clock or SystemClock()).now(),
        notes=tuple(notes),
    )


def _is_valid_echo_call(calls: tuple[ToolCall, ...]) -> bool:
    if len(calls) != 1 or calls[0].name != _ECHO.name:
        return False
    try:
        arguments = json.loads(calls[0].arguments)
    except ValueError:
        return False
    return (
        isinstance(arguments, dict)
        and set(arguments) == {"text"}
        and isinstance(arguments["text"], str)
    )
