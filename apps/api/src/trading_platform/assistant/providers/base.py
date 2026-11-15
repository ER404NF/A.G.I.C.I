"""The provider contract (M10.3) and the plain data it moves.

Everything here is vendor-neutral: the model name is a value passed in, never a constant, so a
provider or model can be replaced without touching the assistant's domain contracts (M10.1, M10.2).

Two rules shape the types. A tool call's arguments stay the RAW text the model produced until the
tool-call validator has parsed them strictly (M10.9, M10.11): a provider never repairs, coerces or
guesses them. And the model's separate "reasoning" output has no field here at all (M10.54): it
cannot be shown or stored by accident because nothing carries it.
"""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

Role = Literal["system", "user", "assistant", "tool"]
ToolChoice = Literal["auto", "none"]
HealthStatus = Literal["OK", "DEGRADED", "DOWN", "UNCONFIGURED"]

_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_TEMPERATURE = 2.0


class ProviderErrorCode:
    """Why a call failed, as a closed set the orchestrator can act on (M10.58)."""

    UNCONFIGURED = "PROVIDER_UNCONFIGURED"
    AUTH = "PROVIDER_AUTH"
    RATE_LIMITED = "PROVIDER_RATE_LIMITED"
    TIMEOUT = "PROVIDER_TIMEOUT"
    UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    REJECTED_REQUEST = "PROVIDER_REJECTED_REQUEST"
    NOT_FOUND = "PROVIDER_NOT_FOUND"
    BAD_RESPONSE = "PROVIDER_BAD_RESPONSE"
    STREAM_INTERRUPTED = "PROVIDER_STREAM_INTERRUPTED"
    REDIRECTED = "PROVIDER_REDIRECTED"


class ProviderError(Exception):
    """A provider call failed. The message never carries a credential, a prompt or a response
    body."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


class TransientProviderError(ProviderError):
    """A failure worth retrying (rate limit, timeout, a server that is briefly not there): the call
    has no side effects, so repeating it is safe (M10.58)."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(
            code,
            message,
            retryable=True,
            status_code=status_code,
            retry_after_seconds=retry_after_seconds,
        )


@dataclass(frozen=True)
class ToolCall:
    """A call the model asked for. ``arguments`` is the model's own JSON text, unvalidated."""

    id: str
    name: str
    arguments: str

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("a tool call needs an id")
        if not self.name:
            raise ValueError("a tool call needs a name")


@dataclass(frozen=True)
class ToolDeclaration:
    """A tool offered to the model: a name, what it is for and a STRICT JSON Schema (M10.9)."""

    name: str
    description: str
    parameters: Mapping[str, Any]

    def __post_init__(self) -> None:
        if _TOOL_NAME.fullmatch(self.name) is None:
            raise ValueError(f"tool name {self.name!r} is not letters, digits, '_' and '-' (1-64)")
        if not self.description.strip():
            raise ValueError(f"tool {self.name!r} needs a description")
        if self.parameters.get("type") != "object":
            raise ValueError(f"tool {self.name!r}: the parameters are a JSON Schema object")
        if self.parameters.get("additionalProperties") is not False:
            raise ValueError(f"tool {self.name!r}: the schema must set additionalProperties false")


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None

    def __post_init__(self) -> None:
        if self.tool_calls and self.role != "assistant":
            raise ValueError("only an assistant message carries tool calls")
        if self.role == "tool":
            if not self.tool_call_id:
                raise ValueError("a tool message answers a tool call: it needs tool_call_id")
            if self.content is None:
                raise ValueError("a tool message needs its result as content")
        elif self.tool_call_id is not None:
            raise ValueError("only a tool message has tool_call_id")
        if self.role in ("system", "user") and not (self.content or "").strip():
            raise ValueError(f"a {self.role} message needs content")
        if self.role == "assistant" and self.content is None and not self.tool_calls:
            raise ValueError("an assistant message needs content or tool calls")


@dataclass(frozen=True)
class LLMRequest:
    model: str
    messages: tuple[ChatMessage, ...]
    tools: tuple[ToolDeclaration, ...] = ()
    tool_choice: ToolChoice = "auto"
    temperature: float = 0.0
    max_tokens: int | None = None

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("a request names its model")
        if not self.messages:
            raise ValueError("a request needs at least one message")
        if not 0 <= self.temperature <= MAX_TEMPERATURE:
            raise ValueError(f"temperature is between 0 and {MAX_TEMPERATURE:g}")
        if self.max_tokens is not None and self.max_tokens < 1:
            raise ValueError("max_tokens is at least 1")
        names = [tool.name for tool in self.tools]
        if len(set(names)) != len(names):
            raise ValueError("tool names are unique within a request")


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class LLMResponse:
    model: str
    content: str | None
    tool_calls: tuple[ToolCall, ...]
    finish_reason: str | None
    usage: Usage | None = None
    request_id: str | None = None
    # the model the provider SAYS answered (M10.57); ``model`` is that, or the one asked for
    # when the provider did not say. Hosted endpoints can change what is behind a name.
    reported_model: str | None = None


@dataclass(frozen=True)
class ToolCallDelta:
    """A piece of a streamed tool call; the pieces of one call share an ``index``."""

    index: int
    id: str | None = None
    name: str | None = None
    arguments: str = ""


@dataclass(frozen=True)
class LLMChunk:
    content: str = ""
    tool_calls: tuple[ToolCallDelta, ...] = ()
    finish_reason: str | None = None
    usage: Usage | None = None
    model: str | None = None  # the model the provider says is answering, when it says


@dataclass(frozen=True)
class ProviderHealth:
    status: HealthStatus
    detail: str
    checked_at: datetime
    latency_ms: float | None = None


@dataclass(frozen=True)
class ModelCapabilities:
    """What a model can do (M10.56): configured or discovered, and only believed once tested.

    ``checked_at`` is None until a probe has actually exercised the capability; a ``True`` with no
    ``checked_at`` is a claim, not a finding. Support is never inferred from the model's name.
    """

    provider: str
    model_id: str
    context_limit: int | None = None
    streaming: bool = False
    tool_calling: bool = False
    structured_output: bool = False
    multimodal: bool = False
    reasoning_controls: bool = False
    checked_at: datetime | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def verified(self) -> bool:
        return self.checked_at is not None


class LLMProvider(Protocol):
    """One vendor behind the assistant (M10.3). No frontend code ever sees a credential."""

    name: str

    async def chat(self, request: LLMRequest) -> LLMResponse: ...

    def stream(self, request: LLMRequest) -> AsyncGenerator[LLMChunk]: ...

    async def health(self) -> ProviderHealth: ...

    async def list_capabilities(self) -> ModelCapabilities: ...
