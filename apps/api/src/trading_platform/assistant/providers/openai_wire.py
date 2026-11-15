"""The OpenAI-compatible Chat Completions wire format (M10.4): the one shape the assistant speaks.

Pure functions, no I/O. The format is built and read STRICTLY: a field the format does not promise
is never trusted, a malformed tool call is a ``PROVIDER_BAD_RESPONSE`` rather than something
repaired (M10.11: no best-effort execution), and only the fields that are documented for the
request are sent (nothing is added on the strength of "other compatible servers accept it").

The model's separate reasoning text (``reasoning_content`` and friends) is dropped here, at the
edge, so it can neither be shown nor stored (M10.54).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMChunk,
    LLMRequest,
    LLMResponse,
    ProviderError,
    ProviderErrorCode,
    ToolCall,
    ToolCallDelta,
    Usage,
)

DONE = "[DONE]"


def _bad(message: str) -> ProviderError:
    return ProviderError(ProviderErrorCode.BAD_RESPONSE, message)


# -- request ------------------------------------------------------------------------------------
def message_to_wire(message: ChatMessage) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": message.role}
    if message.role == "tool":
        wire["tool_call_id"] = message.tool_call_id
        wire["content"] = message.content
        return wire
    if message.content is not None:
        wire["content"] = message.content
    if message.tool_calls:
        wire["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in message.tool_calls
        ]
    return wire


def build_chat_payload(request: LLMRequest, *, stream: bool) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": request.model,
        "messages": [message_to_wire(m) for m in request.messages],
        "temperature": request.temperature,
        "stream": stream,
    }
    if request.max_tokens is not None:
        payload["max_tokens"] = request.max_tokens
    if request.tools:
        payload["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": dict(tool.parameters),
                },
            }
            for tool in request.tools
        ]
        payload["tool_choice"] = request.tool_choice
    return payload


# -- response -----------------------------------------------------------------------------------
def _usage(raw: object) -> Usage | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise _bad("usage is not an object")
    numbers = []
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise _bad(f"usage.{key} is not a count")
        numbers.append(value)
    return Usage(*numbers)


def _tool_call(raw: object) -> ToolCall:
    if not isinstance(raw, dict):
        raise _bad("a tool call is not an object")
    function = raw.get("function")
    call_id = raw.get("id")
    if raw.get("type") != "function" or not isinstance(function, dict):
        raise _bad("a tool call is not a function call")
    name, arguments = function.get("name"), function.get("arguments")
    if not isinstance(call_id, str) or not call_id:
        raise _bad("a tool call has no id")
    if not isinstance(name, str) or not name:
        raise _bad("a tool call has no name")
    if not isinstance(arguments, str):
        raise _bad("tool call arguments are not text")
    return ToolCall(call_id, name, arguments)


def _reported(model: object) -> str | None:
    """The model name a provider gave, if it gave a usable one."""

    return model if isinstance(model, str) and model.strip() else None


def parse_chat_response(body: object, *, fallback_model: str) -> LLMResponse:
    if not isinstance(body, dict):
        raise _bad("the response is not an object")
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise _bad("the response has no choice")
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        raise _bad("the choice has no message")
    content = message.get("content")
    if content is not None and not isinstance(content, str):
        raise _bad("message content is not text")
    raw_calls = message.get("tool_calls") or []
    if not isinstance(raw_calls, list):
        raise _bad("tool_calls is not a list")
    calls = tuple(_tool_call(raw) for raw in raw_calls)
    finish = choice.get("finish_reason")
    if finish is not None and not isinstance(finish, str):
        raise _bad("finish_reason is not text")
    if content is None and not calls:
        raise _bad("the message has neither content nor tool calls")
    model = _reported(body.get("model"))
    request_id = body.get("id")
    return LLMResponse(
        model=model or fallback_model,
        content=content,
        tool_calls=calls,
        finish_reason=finish,
        usage=_usage(body.get("usage")),
        request_id=request_id if isinstance(request_id, str) else None,
        reported_model=model,
    )


# -- streaming ----------------------------------------------------------------------------------
async def iter_sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """The ``data:`` payload of each server-sent event; comments and other fields are ignored."""

    pending: list[str] = []
    async for line in lines:
        line = line.rstrip("\r\n")
        if line == "":
            if pending:
                yield "\n".join(pending)
                pending = []
        elif line.startswith("data:"):
            pending.append(line[5:].removeprefix(" "))
    if pending:
        yield "\n".join(pending)


def _delta_calls(raw: object) -> tuple[ToolCallDelta, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise _bad("delta.tool_calls is not a list")
    deltas = []
    for item in raw:
        if not isinstance(item, dict):
            raise _bad("a tool call delta is not an object")
        index = item.get("index")
        function = item.get("function") or {}
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise _bad("a tool call delta has no index")
        if not isinstance(function, dict):
            raise _bad("a tool call delta function is not an object")
        call_id, name, arguments = item.get("id"), function.get("name"), function.get("arguments")
        if call_id is not None and not isinstance(call_id, str):
            raise _bad("a tool call delta id is not text")
        if name is not None and not isinstance(name, str):
            raise _bad("a tool call delta name is not text")
        if arguments is not None and not isinstance(arguments, str):
            raise _bad("tool call delta arguments are not text")
        deltas.append(ToolCallDelta(index, call_id or None, name or None, arguments or ""))
    return tuple(deltas)


def parse_stream_data(data: str) -> LLMChunk | None:
    """One streamed event as a chunk; ``None`` for the end-of-stream marker."""

    if data.strip() == DONE:
        return None
    try:
        body = json.loads(data)
    except ValueError as exc:
        raise _bad("a stream event is not JSON") from exc
    if not isinstance(body, dict):
        raise _bad("a stream event is not an object")
    usage = _usage(body.get("usage"))
    reported = _reported(body.get("model"))
    choices = body.get("choices")
    if choices is None or choices == []:
        return LLMChunk(usage=usage, model=reported)  # the closing usage-only event of some servers
    if not isinstance(choices, list) or not isinstance(choices[0], dict):
        raise _bad("a stream event has no choice")
    choice = choices[0]
    delta = choice.get("delta") or {}
    if not isinstance(delta, dict):
        raise _bad("a stream event delta is not an object")
    content = delta.get("content")
    if content is not None and not isinstance(content, str):
        raise _bad("delta content is not text")
    finish = choice.get("finish_reason")
    if finish is not None and not isinstance(finish, str):
        raise _bad("finish_reason is not text")
    return LLMChunk(
        content=content or "",
        tool_calls=_delta_calls(delta.get("tool_calls")),
        finish_reason=finish,
        usage=usage,
        model=reported,
    )


@dataclass
class StreamAssembler:
    """Folds streamed chunks into the response a non-streamed call would have returned."""

    model: str
    _content: list[str] = field(default_factory=list)
    _calls: dict[int, dict[str, str]] = field(default_factory=dict)
    _finish: str | None = None
    _usage: Usage | None = None
    _reported: str | None = None

    def add(self, chunk: LLMChunk) -> None:
        if chunk.model:
            self._reported = chunk.model
        if chunk.content:
            self._content.append(chunk.content)
        for delta in chunk.tool_calls:
            slot = self._calls.setdefault(delta.index, {"id": "", "name": "", "arguments": ""})
            if delta.id:
                slot["id"] = delta.id
            if delta.name:
                slot["name"] = delta.name
            slot["arguments"] += delta.arguments
        if chunk.finish_reason is not None:
            self._finish = chunk.finish_reason
        if chunk.usage is not None:
            self._usage = chunk.usage

    def result(self) -> LLMResponse:
        slots = [slot for _, slot in sorted(self._calls.items())]
        if any(not slot["id"] or not slot["name"] for slot in slots):
            raise _bad("a streamed tool call never gave its id or its name")
        calls = tuple(ToolCall(slot["id"], slot["name"], slot["arguments"]) for slot in slots)
        content = "".join(self._content) or None
        if content is None and not calls:
            raise _bad("the stream ended with neither content nor tool calls")
        return LLMResponse(
            model=self._reported or self.model,
            content=content,
            tool_calls=calls,
            finish_reason=self._finish,
            usage=self._usage,
            reported_model=self._reported,
        )
