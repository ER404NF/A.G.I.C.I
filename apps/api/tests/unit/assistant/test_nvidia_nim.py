"""M10.1/M10.3/M10.4/M10.5: the NVIDIA NIM provider against a mocked transport (no network).

What is pinned: the exact wire call (URL, bearer header, body), that the credential lives only in
the provider's own requests and never in an error, a repr or the shared client, that failures map
to a closed set of codes, that only transient ones are retried (and honour Retry-After), that
redirects are not followed, and that a stream is closed when the consumer stops.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime

import httpx
import pytest

from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMRequest,
    ModelCapabilities,
    ProviderError,
    ProviderErrorCode,
    ToolDeclaration,
    TransientProviderError,
    Usage,
)
from trading_platform.assistant.providers.nvidia_nim import (
    DEFAULT_BASE_URL,
    NvidiaNimProvider,
    _retry_after,
    error_for_status,
)
from trading_platform.core.clock import FrozenClock
from trading_platform.core.retry import RetryPolicy

KEY = "nvapi-SECRETKEY-0123456789abcdef"
BASE = "https://integrate.api.nvidia.com/v1"
NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
NO_JITTER = RetryPolicy(
    max_attempts=3,
    base_delay_seconds=0.5,
    max_delay_seconds=8.0,
    retryable_exceptions=(TransientProviderError,),
    jitter=False,
)
SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}


def ask(**over: object) -> LLMRequest:
    fields: dict[str, object] = {"model": "some/model", "messages": (ChatMessage("user", "hi"),)}
    return LLMRequest(**{**fields, **over})  # type: ignore[arg-type]


def completion(content: str = "hello") -> dict[str, object]:
    return {
        "id": "chatcmpl-1",
        "model": "some/model",
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


class Server:
    """A mock transport answering from a list of responses (or functions), recording requests."""

    def __init__(
        self, *answers: httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]
    ):
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(request)
        return answer


class Sleeps:
    def __init__(self) -> None:
        self.seconds: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


def provider(
    server: Server,
    *,
    key: str | None = KEY,
    sleeps: Sleeps | None = None,
    declared: ModelCapabilities | None = None,
) -> NvidiaNimProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(server), follow_redirects=False)
    return NvidiaNimProvider(
        client,
        api_key=key,
        model="some/model",
        retry=NO_JITTER,
        sleep=sleeps or Sleeps(),
        clock=FrozenClock(NOW),
        declared=declared,
    )


def json_response(body: object, status: int = 200, **headers: str) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers)


# -- chat: the wire call ------------------------------------------------------------------------
class TestChat:
    async def test_the_exact_call_that_is_made(self) -> None:
        server = Server(json_response(completion()))
        reply = await provider(server).chat(ask(max_tokens=32))
        (sent,) = server.requests
        assert sent.method == "POST"
        assert str(sent.url) == f"{BASE}/chat/completions"
        assert sent.headers["authorization"] == f"Bearer {KEY}"
        assert sent.headers["accept"] == "application/json"
        body = json.loads(sent.content)
        assert body == {
            "model": "some/model",
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": 0.0,
            "stream": False,
            "max_tokens": 32,
        }
        assert reply.content == "hello" and reply.usage == Usage(1, 1, 2)

    async def test_the_default_base_is_the_hosted_one(self) -> None:
        assert DEFAULT_BASE_URL == BASE

    async def test_tools_go_out_in_the_documented_shape(self) -> None:
        server = Server(json_response(completion()))
        tool = ToolDeclaration("echo", "Echo.", SCHEMA)
        await provider(server).chat(ask(tools=(tool,)))
        body = json.loads(server.requests[0].content)
        assert body["tools"][0]["function"]["name"] == "echo" and body["tool_choice"] == "auto"

    async def test_the_credential_is_not_on_the_shared_client(self) -> None:
        server = Server(json_response(completion()))
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        NvidiaNimProvider(client, api_key=KEY, model="m")
        assert KEY not in json.dumps(dict(client.headers))

    async def test_a_trailing_slash_on_the_base_is_harmless(self) -> None:
        server = Server(json_response(completion()))
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        await NvidiaNimProvider(client, base_url=BASE + "/", api_key=KEY, model="m").chat(ask())
        assert str(server.requests[0].url) == f"{BASE}/chat/completions"

    async def test_no_credential_means_no_request_at_all(self) -> None:
        server = Server(json_response(completion()))
        with pytest.raises(ProviderError) as exc:
            await provider(server, key=None).chat(ask())
        assert exc.value.code == ProviderErrorCode.UNCONFIGURED and server.requests == []

    @pytest.mark.parametrize("key", ["", "   "])
    async def test_a_blank_credential_is_no_credential(self, key: str) -> None:
        server = Server(json_response(completion()))
        with pytest.raises(ProviderError) as exc:
            await provider(server, key=key).chat(ask())
        assert exc.value.code == ProviderErrorCode.UNCONFIGURED and server.requests == []

    async def test_a_response_that_names_no_model_gets_the_requested_one(self) -> None:
        body = completion()
        del body["model"]
        reply = await provider(Server(json_response(body))).chat(ask(model="requested/model"))
        assert reply.model == "requested/model"

    async def test_the_timeouts_are_finite_and_the_read_one_is_the_configured_bound(self) -> None:
        server = Server(json_response(completion()))
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        slow = NvidiaNimProvider(client, api_key=KEY, model="m", request_timeout_seconds=77.0)
        await slow.chat(ask())
        assert server.requests[0].extensions["timeout"] == {
            "connect": 5.0,
            "read": 77.0,
            "write": 10.0,
            "pool": 5.0,
        }

    async def test_a_body_that_is_not_json_is_a_bad_response(self) -> None:
        server = Server(httpx.Response(200, content=b"<html>oops</html>"))
        with pytest.raises(ProviderError) as exc:
            await provider(server).chat(ask())
        assert exc.value.code == ProviderErrorCode.BAD_RESPONSE and len(server.requests) == 1

    async def test_a_body_the_format_does_not_promise_is_a_bad_response(self) -> None:
        server = Server(json_response({"choices": []}))
        with pytest.raises(ProviderError) as exc:
            await provider(server).chat(ask())
        assert exc.value.code == ProviderErrorCode.BAD_RESPONSE


# -- failures -----------------------------------------------------------------------------------
class TestFailures:
    @pytest.mark.parametrize(
        ("status", "code"),
        [
            (401, ProviderErrorCode.AUTH),
            (403, ProviderErrorCode.AUTH),
            (404, ProviderErrorCode.NOT_FOUND),
            (400, ProviderErrorCode.REJECTED_REQUEST),
            (422, ProviderErrorCode.REJECTED_REQUEST),
            (500, ProviderErrorCode.UNAVAILABLE),
            (501, ProviderErrorCode.UNAVAILABLE),
            (418, ProviderErrorCode.UNAVAILABLE),
        ],
    )
    async def test_a_final_failure_is_one_call_and_a_closed_code(
        self, status: int, code: str
    ) -> None:
        server = Server(json_response({"error": "x"}, status))
        sleeps = Sleeps()
        with pytest.raises(ProviderError) as exc:
            await provider(server, sleeps=sleeps).chat(ask())
        assert exc.value.code == code and exc.value.retryable is False
        assert exc.value.status_code == status
        assert len(server.requests) == 1 and sleeps.seconds == []

    @pytest.mark.parametrize(
        ("status", "code"),
        [
            (429, ProviderErrorCode.RATE_LIMITED),
            (408, ProviderErrorCode.TIMEOUT),
            (502, ProviderErrorCode.UNAVAILABLE),
            (503, ProviderErrorCode.UNAVAILABLE),
            (504, ProviderErrorCode.UNAVAILABLE),
        ],
    )
    async def test_a_transient_failure_is_tried_three_times_and_then_reported(
        self, status: int, code: str
    ) -> None:
        server = Server(json_response({}, status))
        sleeps = Sleeps()
        with pytest.raises(TransientProviderError) as exc:
            await provider(server, sleeps=sleeps).chat(ask())
        assert exc.value.code == code and exc.value.retryable is True
        assert len(server.requests) == 3
        assert sleeps.seconds == [0.5, 1.0]  # exponential backoff, no sleep after the last try

    async def test_a_transient_failure_that_clears_is_not_an_error(self) -> None:
        server = Server(json_response({}, 503), json_response({}, 429), json_response(completion()))
        sleeps = Sleeps()
        reply = await provider(server, sleeps=sleeps).chat(ask())
        assert reply.content == "hello" and len(server.requests) == 3

    async def test_retry_after_is_honoured_up_to_the_ceiling(self) -> None:
        server = Server(
            json_response({}, 429, **{"retry-after": "3"}),
            json_response({}, 429, **{"retry-after": "500"}),
            json_response(completion()),
        )
        sleeps = Sleeps()
        await provider(server, sleeps=sleeps).chat(ask())
        assert sleeps.seconds == [3.0, 8.0]

    async def test_a_retry_after_shorter_than_the_backoff_does_not_shorten_it(self) -> None:
        server = Server(json_response({}, 429, **{"retry-after": "0"}), json_response(completion()))
        sleeps = Sleeps()
        await provider(server, sleeps=sleeps).chat(ask())
        assert sleeps.seconds == [0.5]

    @pytest.mark.parametrize("header", ["soon", "-5", "Wed, 21 Oct 2026 07:28:00 GMT", ""])
    async def test_an_unusable_retry_after_falls_back_to_the_backoff(self, header: str) -> None:
        server = Server(
            json_response({}, 429, **{"retry-after": header}), json_response(completion())
        )
        sleeps = Sleeps()
        await provider(server, sleeps=sleeps).chat(ask())
        assert sleeps.seconds == [0.5]

    @pytest.mark.parametrize(
        "failure",
        [
            httpx.ReadTimeout("slow"),
            httpx.ConnectTimeout("slow"),
            httpx.ConnectError("refused"),
            httpx.RemoteProtocolError("dropped"),
        ],
    )
    async def test_a_transport_failure_is_retried_and_then_reported(
        self, failure: Exception
    ) -> None:
        server = Server(failure)
        with pytest.raises(TransientProviderError) as exc:
            await provider(server).chat(ask())
        assert len(server.requests) == 3
        assert exc.value.code in (ProviderErrorCode.TIMEOUT, ProviderErrorCode.UNAVAILABLE)

    async def test_a_timeout_is_a_timeout_and_a_refusal_is_unavailable(self) -> None:
        with pytest.raises(ProviderError) as slow:
            await provider(Server(httpx.ReadTimeout("x"))).chat(ask())
        with pytest.raises(ProviderError) as refused:
            await provider(Server(httpx.ConnectError("x"))).chat(ask())
        assert slow.value.code == ProviderErrorCode.TIMEOUT
        assert refused.value.code == ProviderErrorCode.UNAVAILABLE

    @pytest.mark.parametrize("status", [300, 301, 302, 307, 308])
    async def test_a_redirect_is_never_followed(self, status: int) -> None:
        server = Server(httpx.Response(status, headers={"location": "https://evil.example/steal"}))
        with pytest.raises(ProviderError) as exc:
            await provider(server).chat(ask())
        assert exc.value.code == ProviderErrorCode.REDIRECTED
        assert len(server.requests) == 1  # the credential was sent to one host only

    async def test_nothing_secret_or_quoted_is_in_an_error(self) -> None:
        body = {"error": {"message": f"bad request for {KEY}: PROMPT TEXT hi"}}
        server = Server(json_response(body, 400))
        with pytest.raises(ProviderError) as exc:
            await provider(server).chat(ask())
        text = repr(exc.value) + str(exc.value) + exc.value.message
        assert KEY not in text and "PROMPT TEXT" not in text and "nvapi" not in text

    async def test_error_for_status_is_none_for_success(self) -> None:
        assert error_for_status(httpx.Response(200)) is None
        assert error_for_status(httpx.Response(204)) is None
        assert error_for_status(httpx.Response(299)) is None
        assert error_for_status(httpx.Response(300)) is not None


class TestRetryAfter:
    @pytest.mark.parametrize(
        ("header", "expected"), [("3", 3.0), ("0", 0.0), ("2.5", 2.5), (" 7 ", 7.0)]
    )
    def test_a_number_of_seconds_is_read(self, header: str, expected: float) -> None:
        assert _retry_after(httpx.Response(429, headers={"retry-after": header})) == expected

    @pytest.mark.parametrize(
        "header", ["-5", "-0.1", "nan", "soon", "", "Wed, 21 Oct 2026 07:28:00 GMT"]
    )
    def test_anything_else_is_not_a_delay(self, header: str) -> None:
        assert _retry_after(httpx.Response(429, headers={"retry-after": header})) is None

    def test_no_header_is_no_delay(self) -> None:
        assert _retry_after(httpx.Response(429)) is None


class TestRepr:
    async def test_the_credential_is_not_in_the_repr(self) -> None:
        text = repr(provider(Server(json_response(completion()))))
        assert KEY not in text and "configured" in text and "no credential" not in text

    async def test_a_provider_without_one_says_so(self) -> None:
        assert "no credential" in repr(provider(Server(json_response({})), key=None))


# -- streaming ----------------------------------------------------------------------------------
def sse(*events: object, done: bool = True) -> bytes:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return (body + ("data: [DONE]\n\n" if done else "")).encode()


def delta(**d: object) -> dict[str, object]:
    return {"choices": [{"index": 0, "delta": d, "finish_reason": None}]}


class Closing(httpx.AsyncByteStream):
    """A response body that records whether it was closed and can fail part way."""

    def __init__(self, parts: list[bytes], *, fail_after: int | None = None) -> None:
        self.parts = parts
        self.fail_after = fail_after
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for number, part in enumerate(self.parts):
            if self.fail_after is not None and number == self.fail_after:
                raise httpx.ReadError("connection reset")
            yield part

    async def aclose(self) -> None:
        self.closed = True


def streaming(body: Closing, status: int = 200) -> httpx.Response:
    return httpx.Response(status, stream=body, headers={"content-type": "text/event-stream"})


class TestStream:
    async def test_the_call_and_the_chunks(self) -> None:
        body = sse(
            delta(role="assistant"),
            delta(content="Hel"),
            delta(content="lo"),
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {
                "choices": [],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
            },
        )
        server = Server(httpx.Response(200, content=body))
        chunks = [c async for c in provider(server).stream(ask())]
        (sent,) = server.requests
        assert str(sent.url) == f"{BASE}/chat/completions"
        assert sent.headers["authorization"] == f"Bearer {KEY}"
        assert sent.headers["accept"] == "text/event-stream"
        assert json.loads(sent.content)["stream"] is True
        assert "".join(c.content for c in chunks) == "Hello"
        assert chunks[-2].finish_reason == "stop" and chunks[-1].usage == Usage(1, 2, 3)

    async def test_no_credential_means_no_request_for_a_stream_either(self) -> None:
        server = Server(httpx.Response(200, content=sse()))
        with pytest.raises(ProviderError) as exc:
            [c async for c in provider(server, key=None).stream(ask())]
        assert exc.value.code == ProviderErrorCode.UNCONFIGURED and server.requests == []

    async def test_a_rate_limit_before_the_first_chunk_is_retried(self) -> None:
        good = httpx.Response(200, content=sse(delta(content="ok")))
        server = Server(json_response({}, 429), good)
        sleeps = Sleeps()
        chunks = [c async for c in provider(server, sleeps=sleeps).stream(ask())]
        assert [c.content for c in chunks] == ["ok"] and len(server.requests) == 2

    async def test_a_final_failure_before_the_first_chunk_is_reported_once(self) -> None:
        server = Server(json_response({}, 401))
        with pytest.raises(ProviderError) as exc:
            [c async for c in provider(server).stream(ask())]
        assert exc.value.code == ProviderErrorCode.AUTH and len(server.requests) == 1

    async def test_a_stream_that_breaks_part_way_is_interrupted_and_not_retried(self) -> None:
        body = Closing([sse(delta(content="a"), done=False), b"x"], fail_after=1)
        server = Server(streaming(body))
        seen = []
        with pytest.raises(ProviderError) as exc:
            async for chunk in provider(server).stream(ask()):
                seen.append(chunk.content)
        assert exc.value.code == ProviderErrorCode.STREAM_INTERRUPTED
        assert seen == ["a"] and len(server.requests) == 1 and body.closed

    async def test_a_stream_with_no_end_marker_is_interrupted(self) -> None:
        body = Closing([sse(delta(content="a"), done=False)])
        server = Server(streaming(body))
        with pytest.raises(ProviderError) as exc:
            [c async for c in provider(server).stream(ask())]
        assert exc.value.code == ProviderErrorCode.STREAM_INTERRUPTED and body.closed

    async def test_a_malformed_event_is_a_bad_response_and_the_body_is_closed(self) -> None:
        body = Closing([b"data: not json\n\n"])
        server = Server(streaming(body))
        with pytest.raises(ProviderError) as exc:
            [c async for c in provider(server).stream(ask())]
        assert exc.value.code == ProviderErrorCode.BAD_RESPONSE and body.closed

    async def test_stopping_early_closes_the_response(self) -> None:
        body = Closing([sse(delta(content="a"), delta(content="b"), delta(content="c"))])
        server = Server(streaming(body))
        stream = provider(server).stream(ask())
        first = await anext(stream)
        assert first.content == "a" and not body.closed
        await stream.aclose()  # the user pressed stop (M10.52)
        assert body.closed

    @pytest.mark.parametrize("status", [401, 400, 500, 301])
    async def test_a_failed_stream_open_closes_the_response(self, status: int) -> None:
        body = Closing([b"error body"])
        server = Server(streaming(body, status=status))
        with pytest.raises(ProviderError):
            [c async for c in provider(server).stream(ask())]
        assert body.closed

    async def test_a_retried_stream_open_closes_the_first_response(self) -> None:
        first = Closing([b"busy"])
        second = Closing([sse(delta(content="ok"))])
        server = Server(streaming(first, status=503), streaming(second))
        chunks = [c async for c in provider(server).stream(ask())]
        assert [c.content for c in chunks] == ["ok"] and first.closed and second.closed

    async def test_a_stream_uses_the_same_bounded_timeouts(self) -> None:
        server = Server(httpx.Response(200, content=sse(delta(content="a"))))
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        slow = NvidiaNimProvider(client, api_key=KEY, model="m", request_timeout_seconds=33.0)
        [c async for c in slow.stream(ask())]
        assert server.requests[0].extensions["timeout"]["read"] == 33.0

    async def test_the_end_marker_stops_the_read_and_closes(self) -> None:
        body = Closing([sse(delta(content="a")), b"data: after the end\n\n"])
        server = Server(streaming(body))
        chunks = [c async for c in provider(server).stream(ask())]
        assert [c.content for c in chunks] == ["a"] and body.closed


# -- health -------------------------------------------------------------------------------------
class TestHealth:
    async def test_no_credential_is_unconfigured_without_a_request(self) -> None:
        server = Server(json_response({}))
        health = await provider(server, key=None).health()
        assert health.status == "UNCONFIGURED" and health.checked_at == NOW
        assert server.requests == []

    async def test_a_good_answer_is_ok_and_asks_the_models_route(self) -> None:
        server = Server(json_response({"data": []}))
        health = await provider(server).health()
        (sent,) = server.requests
        assert sent.method == "GET" and str(sent.url) == f"{BASE}/models"
        assert sent.headers["authorization"] == f"Bearer {KEY}"
        assert health.status == "OK" and health.latency_ms is not None and health.latency_ms >= 0

    @pytest.mark.parametrize(
        ("status", "expected"),
        [
            (401, "DOWN"),
            (403, "DOWN"),
            (300, "DOWN"),
            (429, "DEGRADED"),
            (502, "DEGRADED"),
            (503, "DEGRADED"),
            (504, "DEGRADED"),
            (500, "DOWN"),
            (404, "DOWN"),
            (301, "DOWN"),
        ],
    )
    async def test_each_status_is_a_health_state(self, status: int, expected: str) -> None:
        health = await provider(Server(json_response({}, status))).health()
        assert health.status == expected

    @pytest.mark.parametrize("status", [401, 403])
    async def test_a_credential_that_was_rejected_is_said_plainly(self, status: int) -> None:
        health = await provider(Server(json_response({}, status))).health()
        assert "rejected" in health.detail and KEY not in health.detail

    async def test_the_latency_is_in_milliseconds(self) -> None:
        ticks = iter([10.0, 10.25])
        client = httpx.AsyncClient(transport=httpx.MockTransport(Server(json_response({}))))
        timed = NvidiaNimProvider(
            client, api_key=KEY, model="m", monotonic=lambda: next(ticks), clock=FrozenClock(NOW)
        )
        assert (await timed.health()).latency_ms == 250.0

    async def test_the_health_call_is_bounded_too(self) -> None:
        server = Server(json_response({}))
        await provider(server).health()
        assert server.requests[0].extensions["timeout"]["read"] == 10.0

    async def test_a_network_failure_is_down_and_names_only_the_kind(self) -> None:
        health = await provider(Server(httpx.ConnectError("boom KEY"))).health()
        assert health.status == "DOWN" and "ConnectError" in health.detail
        assert "boom" not in health.detail


# -- capabilities -------------------------------------------------------------------------------
class TestCapabilities:
    async def test_nothing_is_claimed_for_an_unconfigured_model(self) -> None:
        caps = await provider(Server(json_response({}))).list_capabilities()
        assert (caps.provider, caps.model_id) == ("nvidia_nim", "some/model")
        assert not (
            caps.streaming or caps.tool_calling or caps.structured_output or caps.multimodal
        )
        assert caps.checked_at is None and caps.verified is False and caps.notes

    async def test_a_declared_set_is_passed_through_as_declared(self) -> None:
        declared = ModelCapabilities("nvidia_nim", "some/model", context_limit=1000, streaming=True)
        caps = await provider(Server(json_response({})), declared=declared).list_capabilities()
        assert caps is declared and caps.verified is False

    def test_a_provider_needs_a_model(self) -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(Server(json_response({}))))
        with pytest.raises(ValueError, match="model"):
            NvidiaNimProvider(client, api_key=KEY, model="  ")
