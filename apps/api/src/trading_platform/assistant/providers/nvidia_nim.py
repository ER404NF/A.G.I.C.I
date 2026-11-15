"""NVIDIA NIM through its OpenAI-compatible Chat Completions API (M10.1, M10.3, M10.4).

Hosted base ``https://integrate.api.nvidia.com/v1``, ``POST /chat/completions``, ``GET /models``,
bearer authentication (reverified 2026-10-19, ADR-0051). The model is a configured value; nothing
here names one. The same class serves any OpenAI-compatible server (a local NIM, a fallback) given
another base URL, but only a provider the owner has configured is ever used (M10.58).

What this module guarantees about the credential: it is held only by this object, sent only in the
``Authorization`` header of a request made here, never put on the shared HTTP client, never in an
error, a repr or a log line, and never re-sent to another host (redirects are not followed).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import datetime

import httpx

from trading_platform.assistant.providers.base import (
    LLMChunk,
    LLMRequest,
    LLMResponse,
    ModelCapabilities,
    ProviderError,
    ProviderErrorCode,
    ProviderHealth,
    TransientProviderError,
)
from trading_platform.assistant.providers.openai_wire import (
    build_chat_payload,
    iter_sse_data,
    parse_chat_response,
    parse_stream_data,
)
from trading_platform.core.clock import Clock, SystemClock
from trading_platform.core.retry import RetryPolicy

NAME = "nvidia_nim"
DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"

# initial attempt + two retries, only for transient failures of a call that has no side effects
DEFAULT_RETRY = RetryPolicy(
    max_attempts=3,
    base_delay_seconds=0.5,
    max_delay_seconds=8.0,
    retryable_exceptions=(TransientProviderError,),
)

_RETRY_STATUSES = frozenset({502, 503, 504})


def _timeout(read_seconds: float) -> httpx.Timeout:
    return httpx.Timeout(connect=5.0, read=read_seconds, write=10.0, pool=5.0)


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after", "").strip()
    try:
        seconds = float(raw)
    except ValueError:
        return None  # an HTTP-date form is not honoured: the policy's own delay is used instead
    return seconds if seconds >= 0 else None


def error_for_status(response: httpx.Response) -> ProviderError | None:
    """The failure a response status means, or None for success. Bodies are never quoted."""

    status = response.status_code
    if 200 <= status < 300:
        return None
    if 300 <= status < 400:
        return ProviderError(
            ProviderErrorCode.REDIRECTED,
            f"the provider answered {status}; redirects are not followed",
            status_code=status,
        )
    if status in (401, 403):
        return ProviderError(
            ProviderErrorCode.AUTH, "the provider rejected the credential", status_code=status
        )
    if status == 404:
        return ProviderError(
            ProviderErrorCode.NOT_FOUND, "the provider has no such model or route", status_code=404
        )
    if status in (400, 422):
        return ProviderError(
            ProviderErrorCode.REJECTED_REQUEST,
            f"the provider rejected the request ({status})",
            status_code=status,
        )
    if status in (408, 429):
        code = ProviderErrorCode.RATE_LIMITED if status == 429 else ProviderErrorCode.TIMEOUT
        return TransientProviderError(
            code,
            f"the provider answered {status}",
            status_code=status,
            retry_after_seconds=_retry_after(response),
        )
    if status in _RETRY_STATUSES:
        return TransientProviderError(
            ProviderErrorCode.UNAVAILABLE, f"the provider answered {status}", status_code=status
        )
    return ProviderError(
        ProviderErrorCode.UNAVAILABLE, f"the provider answered {status}", status_code=status
    )


class NvidiaNimProvider:
    name = NAME

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None,
        model: str,
        request_timeout_seconds: float = 120.0,
        declared: ModelCapabilities | None = None,
        retry: RetryPolicy = DEFAULT_RETRY,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Clock | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not model.strip():
            raise ValueError("a provider needs a model")
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._api_key = (api_key or "").strip() or None
        self._model = model
        self._read_timeout = request_timeout_seconds
        self._declared = declared
        self._retry = retry
        self._sleep = sleep
        self._clock = clock or SystemClock()
        self._monotonic = monotonic

    def __repr__(self) -> str:
        configured = "configured" if self._api_key else "no credential"
        return f"NvidiaNimProvider({self._base_url}, model={self._model!r}, {configured})"

    # -- plumbing -------------------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        if self._api_key is None:
            raise ProviderError(
                ProviderErrorCode.UNCONFIGURED, "no credential is configured for the provider"
            )
        return {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}

    def _transport_error(self, exc: httpx.HTTPError) -> TransientProviderError:
        if isinstance(exc, httpx.TimeoutException):
            return TransientProviderError(ProviderErrorCode.TIMEOUT, "the provider timed out")
        return TransientProviderError(
            ProviderErrorCode.UNAVAILABLE,
            f"the provider could not be reached ({type(exc).__name__})",
        )

    async def _attempts(self, send: Callable[[], Awaitable[httpx.Response]]) -> httpx.Response:
        """``send`` until it succeeds, a failure is final, or the policy's attempts are used up.

        Only transient failures are retried (no side effects exist to repeat) and a ``Retry-After``
        the provider gave is honoured up to the policy's own ceiling.
        """

        attempt = 0
        while True:
            attempt += 1
            try:
                try:
                    response = await send()
                except httpx.HTTPError as exc:
                    raise self._transport_error(exc) from None
                error = error_for_status(response)
                if error is not None:
                    await response.aclose()
                    raise error
                return response
            except TransientProviderError as exc:
                if attempt >= self._retry.max_attempts:
                    raise
                delay = self._retry.delay_for_attempt(attempt)
                if exc.retry_after_seconds is not None:
                    delay = min(max(delay, exc.retry_after_seconds), self._retry.max_delay_seconds)
                await self._sleep(delay)

    # -- the contract ---------------------------------------------------------------------------
    async def chat(self, request: LLMRequest) -> LLMResponse:
        headers = self._headers()
        payload = build_chat_payload(request, stream=False)

        async def send() -> httpx.Response:
            return await self._client.post(
                f"{self._base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=_timeout(self._read_timeout),
            )

        response = await self._attempts(send)
        try:
            body = response.json()
        except ValueError:
            raise ProviderError(
                ProviderErrorCode.BAD_RESPONSE, "the response is not JSON"
            ) from None
        return parse_chat_response(body, fallback_model=request.model)

    async def stream(self, request: LLMRequest) -> AsyncGenerator[LLMChunk]:
        headers = {**self._headers(), "Accept": "text/event-stream"}
        payload = build_chat_payload(request, stream=True)

        async def send() -> httpx.Response:
            built = self._client.build_request(
                "POST",
                f"{self._base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=_timeout(self._read_timeout),
            )
            return await self._client.send(built, stream=True)

        response = await self._attempts(send)
        finished = False
        try:
            async for data in iter_sse_data(response.aiter_lines()):
                chunk = parse_stream_data(data)
                if chunk is None:
                    finished = True
                    break
                yield chunk
        except httpx.HTTPError:
            raise ProviderError(
                ProviderErrorCode.STREAM_INTERRUPTED,
                "the stream broke before it finished; nothing is retried mid-stream",
            ) from None
        finally:
            await response.aclose()
        if not finished:
            raise ProviderError(
                ProviderErrorCode.STREAM_INTERRUPTED, "the stream ended without its end marker"
            )

    async def health(self) -> ProviderHealth:
        now: datetime = self._clock.now()
        if self._api_key is None:
            return ProviderHealth("UNCONFIGURED", "no credential is configured", now)
        started = self._monotonic()
        try:
            response = await self._client.get(
                f"{self._base_url}/models",
                headers=self._headers(),
                timeout=_timeout(10.0),
            )
        except httpx.HTTPError as exc:
            return ProviderHealth("DOWN", f"unreachable ({type(exc).__name__})", now)
        latency = (self._monotonic() - started) * 1000
        status = response.status_code
        if status in (401, 403):
            return ProviderHealth("DOWN", "the credential was rejected", now, latency)
        if status == 429 or status in _RETRY_STATUSES:
            return ProviderHealth("DEGRADED", f"the provider answered {status}", now, latency)
        if 200 <= status < 300:
            return ProviderHealth("OK", "reachable and the credential was accepted", now, latency)
        return ProviderHealth("DOWN", f"the provider answered {status}", now, latency)

    async def list_capabilities(self) -> ModelCapabilities:
        """What is configured for the model. Nothing is claimed beyond that, and nothing here has
        been tested: ``checked_at`` stays unset until ``probe_capabilities`` has run."""

        if self._declared is not None:
            return self._declared
        return ModelCapabilities(
            provider=NAME,
            model_id=self._model,
            notes=("nothing is declared for this model and nothing has been probed",),
        )
