"""A scripted provider for tests and for running the assistant with no model connected.

It answers from a script a test wrote, or, with no script, with one plainly labelled sentence, so
nothing downstream can mistake it for a model. It is refused in production (``AiSettings``): a
product that answers from a script would be a product that lies about having an assistant.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncGenerator, Callable, Iterable
from dataclasses import dataclass, field

from trading_platform.assistant.providers.base import (
    LLMChunk,
    LLMRequest,
    LLMResponse,
    ModelCapabilities,
    ProviderError,
    ProviderHealth,
    ToolCallDelta,
)
from trading_platform.core.clock import Clock, SystemClock

NAME = "fake"
NO_MODEL_SENTENCE = "No model is connected: this is a scripted provider, not an assistant."

Step = LLMResponse | ProviderError | Callable[[LLMRequest], LLMResponse]


@dataclass
class ScriptedProvider:
    """Each call takes the next step: a response, an error to raise, or a function of the request.

    ``requests`` records everything it was asked, so a test can check exactly what the assistant
    sent (the tools it offered, the messages it built) without a network.
    """

    steps: Iterable[Step] = ()
    capabilities: ModelCapabilities | None = None
    clock: Clock = field(default_factory=SystemClock)
    name: str = NAME
    requests: list[LLMRequest] = field(default_factory=list)
    delay_seconds: float = 0.0  # a pause before every reply, to test slow models
    chunk_delay_seconds: float = 0.0  # a pause between the pieces of a streamed reply
    cancelled: int = 0  # how many streams were closed before they finished

    def __post_init__(self) -> None:
        self._queue: deque[Step] = deque(self.steps)

    def _next(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if not self._queue:
            return LLMResponse(
                model=request.model,
                content=NO_MODEL_SENTENCE,
                tool_calls=(),
                finish_reason="stop",
            )
        step = self._queue.popleft()
        if isinstance(step, ProviderError):
            raise step
        if isinstance(step, LLMResponse):
            return step
        return step(request)

    async def chat(self, request: LLMRequest) -> LLMResponse:
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        return self._next(request)

    async def stream(self, request: LLMRequest) -> AsyncGenerator[LLMChunk]:
        response = self._next(request)
        finished = False
        try:
            if self.delay_seconds:
                await asyncio.sleep(self.delay_seconds)
            words = (response.content or "").split(" ")
            for index, word in enumerate(words if response.content else []):
                if index and self.chunk_delay_seconds:
                    await asyncio.sleep(self.chunk_delay_seconds)
                yield LLMChunk(
                    content=word if index == 0 else f" {word}", model=response.reported_model
                )
            for index, call in enumerate(response.tool_calls):
                yield LLMChunk(
                    tool_calls=(ToolCallDelta(index, call.id, call.name, call.arguments),),
                    model=response.reported_model,
                )
            yield LLMChunk(
                finish_reason=response.finish_reason or "stop",
                usage=response.usage,
                model=response.reported_model,
            )
            finished = True
        finally:
            if not finished:
                self.cancelled += 1

    async def health(self) -> ProviderHealth:
        return ProviderHealth("OK", "scripted", self.clock.now(), 0.0)

    async def list_capabilities(self) -> ModelCapabilities:
        return self.capabilities or ModelCapabilities(provider=self.name, model_id="scripted")
