"""M10.56: capabilities are tested, never inferred; and the scripted provider the tests use.

The probe's central rule: a model that is *said* to support tool calling but does not make a valid
call to the tool it was offered does not, whatever its declaration or its name says.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from trading_platform.assistant.capabilities import probe_capabilities
from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMRequest,
    LLMResponse,
    ModelCapabilities,
    ProviderError,
    ProviderErrorCode,
    ToolCall,
    Usage,
)
from trading_platform.assistant.providers.fake import NO_MODEL_SENTENCE, ScriptedProvider
from trading_platform.core.clock import FrozenClock

NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def say(text: str) -> LLMResponse:
    return LLMResponse("m", text, (), "stop")


def call(arguments: str = '{"text": "ping"}', name: str = "echo") -> LLMResponse:
    return LLMResponse("m", None, (ToolCall("c1", name, arguments),), "tool_calls")


def request() -> LLMRequest:
    return LLMRequest("m", (ChatMessage("user", "hi"),))


# -- the scripted provider ----------------------------------------------------------------------
class TestScriptedProvider:
    async def test_steps_are_taken_in_order_and_requests_recorded(self) -> None:
        provider = ScriptedProvider([say("one"), say("two")])
        assert (await provider.chat(request())).content == "one"
        assert (await provider.chat(request())).content == "two"
        assert len(provider.requests) == 2

    async def test_a_step_that_is_an_error_is_raised(self) -> None:
        provider = ScriptedProvider([ProviderError(ProviderErrorCode.TIMEOUT, "slow")])
        with pytest.raises(ProviderError) as exc:
            await provider.chat(request())
        assert exc.value.code == ProviderErrorCode.TIMEOUT

    async def test_a_step_may_be_a_function_of_the_request(self) -> None:
        provider = ScriptedProvider([lambda r: say(f"model={r.model}")])
        assert (await provider.chat(request())).content == "model=m"

    async def test_with_no_steps_it_says_plainly_that_no_model_is_connected(self) -> None:
        reply = await ScriptedProvider().chat(request())
        assert reply.content == NO_MODEL_SENTENCE and "scripted" in NO_MODEL_SENTENCE
        assert reply.finish_reason == "stop" and reply.tool_calls == () and reply.model == "m"

    async def test_a_stream_is_the_words_then_the_calls_then_the_finish(self) -> None:
        reply = LLMResponse(
            "m", "a b c", (ToolCall("c1", "echo", "{}"),), "tool_calls", Usage(1, 2, 3)
        )
        chunks = [c async for c in ScriptedProvider([reply]).stream(request())]
        assert "".join(c.content for c in chunks) == "a b c"
        assert chunks[-2].tool_calls[0].name == "echo"
        assert chunks[-1].finish_reason == "tool_calls" and chunks[-1].usage == Usage(1, 2, 3)

    async def test_a_stream_of_a_call_only_reply_has_no_text(self) -> None:
        chunks = [c async for c in ScriptedProvider([call()]).stream(request())]
        assert all(c.content == "" for c in chunks) and len(chunks) == 2

    async def test_a_delay_makes_the_provider_slow(self) -> None:
        provider = ScriptedProvider([say("ok")], delay_seconds=0.05)
        started = asyncio.get_running_loop().time()
        await provider.chat(request())
        assert asyncio.get_running_loop().time() - started >= 0.04

    async def test_a_stream_closed_early_is_counted_and_a_finished_one_is_not(self) -> None:
        provider = ScriptedProvider([say("a b c"), say("d")])
        stream = provider.stream(request())
        await anext(stream)
        await stream.aclose()
        assert provider.cancelled == 1
        assert [c async for c in provider.stream(request())]
        assert provider.cancelled == 1

    async def test_health_and_capabilities(self) -> None:
        provider = ScriptedProvider(clock=FrozenClock(NOW))
        assert (await provider.health()).status == "OK"
        caps = await provider.list_capabilities()
        assert (caps.provider, caps.verified) == ("fake", False)


# -- the probe ----------------------------------------------------------------------------------
GOOD = [say("ok"), say("fine"), call()]  # chat, stream (one step), tool probe


class TestProbe:
    async def test_a_model_that_does_everything_is_verified(self) -> None:
        caps = await probe_capabilities(ScriptedProvider(GOOD), "m", clock=FrozenClock(NOW))
        assert caps.streaming and caps.tool_calling
        assert caps.checked_at == NOW and caps.verified
        assert (caps.provider, caps.model_id) == ("fake", "m")

    async def test_what_was_not_probed_is_false_and_says_so(self) -> None:
        caps = await probe_capabilities(ScriptedProvider(GOOD), "m", clock=FrozenClock(NOW))
        assert not (caps.structured_output or caps.multimodal or caps.reasoning_controls)
        assert any("not probed" in note for note in caps.notes)

    async def test_the_three_questions_are_what_the_model_is_asked(self) -> None:
        provider = ScriptedProvider(GOOD)
        await probe_capabilities(provider, "m")
        plain, streamed, tool = provider.requests
        assert plain.tools == () and streamed.tools == () and len(tool.tools) == 1
        assert tool.tools[0].name == "echo" and all(r.model == "m" for r in provider.requests)

    @pytest.mark.parametrize(
        "answer",
        [
            say("I will not call it"),
            call(name="something_else"),
            call(arguments="{not json"),
            call(arguments='{"text": "ping", "extra": 1}'),
            call(arguments='{"text": 5}'),
            call(arguments="{}"),
            call(arguments='["ping"]'),
            LLMResponse(
                "m",
                None,
                (ToolCall("a", "echo", '{"text":"x"}'), ToolCall("b", "echo", '{"text":"y"}')),
                "tool_calls",
            ),
        ],
    )
    async def test_anything_but_one_valid_call_is_not_tool_calling(
        self, answer: LLMResponse
    ) -> None:
        caps = await probe_capabilities(ScriptedProvider([say("ok"), say("fine"), answer]), "m")
        assert caps.tool_calling is False
        assert any("valid call" in note for note in caps.notes)

    async def test_a_declaration_is_not_a_finding(self) -> None:
        claimed = ModelCapabilities(
            "fake",
            "m",
            context_limit=1000,
            streaming=True,
            tool_calling=True,
            structured_output=True,
        )
        provider = ScriptedProvider(
            [say("ok"), say("fine"), say("no tools here")], capabilities=claimed
        )
        caps = await probe_capabilities(provider, "m")
        assert caps.tool_calling is False and caps.structured_output is False
        assert caps.context_limit == 1000  # the one thing that cannot be probed is carried over

    async def test_a_stream_with_no_text_is_not_streaming(self) -> None:
        silent = LLMResponse("m", None, (ToolCall("c", "echo", "{}"),), "tool_calls")
        caps = await probe_capabilities(ScriptedProvider([say("ok"), silent, call()]), "m")
        assert caps.streaming is False and any("no text" in note for note in caps.notes)

    async def test_a_stream_that_ends_with_nothing_at_all_is_a_failed_stream(self) -> None:
        empty = LLMResponse("m", "", (), "stop")
        caps = await probe_capabilities(ScriptedProvider([say("ok"), empty, call()]), "m")
        assert caps.streaming is False
        assert any("streaming failed (PROVIDER_BAD_RESPONSE)" in note for note in caps.notes)

    async def test_a_stream_that_fails_only_fails_streaming(self) -> None:
        broken = ProviderError(ProviderErrorCode.STREAM_INTERRUPTED, "cut")
        caps = await probe_capabilities(ScriptedProvider([say("ok"), broken, call()]), "m")
        assert caps.streaming is False and caps.tool_calling is True
        assert any("streaming failed" in note for note in caps.notes)

    async def test_a_plain_request_that_fails_is_noted_and_the_rest_still_run(self) -> None:
        broken = ProviderError(ProviderErrorCode.UNAVAILABLE, "down")
        caps = await probe_capabilities(ScriptedProvider([broken, say("fine"), call()]), "m")
        assert caps.streaming and caps.tool_calling
        assert any("plain request failed" in note for note in caps.notes)

    async def test_an_empty_plain_answer_is_noted(self) -> None:
        caps = await probe_capabilities(ScriptedProvider([say("  "), say("fine"), call()]), "m")
        assert any("no text" in note for note in caps.notes)

    async def test_a_tool_request_that_fails_only_fails_tool_calling(self) -> None:
        broken = ProviderError(ProviderErrorCode.REJECTED_REQUEST, "no tools")
        caps = await probe_capabilities(ScriptedProvider([say("ok"), say("fine"), broken]), "m")
        assert caps.tool_calling is False and caps.streaming is True
        assert any("tool calling failed" in note for note in caps.notes)

    @pytest.mark.parametrize("code", [ProviderErrorCode.UNCONFIGURED, ProviderErrorCode.AUTH])
    @pytest.mark.parametrize("position", [0, 1, 2])
    async def test_without_a_working_credential_nothing_can_be_tested(
        self, code: str, position: int
    ) -> None:
        steps: list[LLMResponse | ProviderError] = [say("ok"), say("fine"), call()]
        steps[position] = ProviderError(code, "no key")
        with pytest.raises(ProviderError) as exc:
            await probe_capabilities(ScriptedProvider(steps), "m")
        assert exc.value.code == code

    async def test_the_time_comes_from_the_clock(self) -> None:
        caps = await probe_capabilities(ScriptedProvider(GOOD), "m", clock=FrozenClock(NOW))
        assert caps.checked_at is not None and caps.checked_at.tzinfo is not None
