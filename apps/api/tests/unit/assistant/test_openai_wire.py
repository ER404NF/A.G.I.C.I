"""M10.4: the OpenAI-compatible wire format, built and read strictly. A response the format does not
promise is a PROVIDER_BAD_RESPONSE, never something repaired."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMChunk,
    LLMRequest,
    ProviderError,
    ProviderErrorCode,
    ToolCall,
    ToolCallDelta,
    ToolDeclaration,
    Usage,
)
from trading_platform.assistant.providers.openai_wire import (
    StreamAssembler,
    build_chat_payload,
    iter_sse_data,
    message_to_wire,
    parse_chat_response,
    parse_stream_data,
)

SCHEMA = {
    "type": "object",
    "properties": {"instrument_id": {"type": "string"}},
    "required": ["instrument_id"],
    "additionalProperties": False,
}
TOOL = ToolDeclaration("get_chart_snapshot", "Return canonical chart state.", SCHEMA)


def request(**over: Any) -> LLMRequest:
    fields: dict[str, Any] = {"model": "some/model", "messages": (ChatMessage("user", "hi"),)}
    return LLMRequest(**{**fields, **over})


def bad(exc: pytest.ExceptionInfo[ProviderError]) -> None:
    assert exc.value.code == ProviderErrorCode.BAD_RESPONSE
    assert exc.value.retryable is False


def good_body(**message: Any) -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "model": "served/model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "hello", **message},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


# -- the request --------------------------------------------------------------------------------
class TestRequest:
    def test_a_plain_request(self) -> None:
        assert build_chat_payload(request(), stream=False) == {
            "model": "some/model",
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": 0.0,
            "stream": False,
        }

    def test_nothing_undocumented_is_sent(self) -> None:
        payload = build_chat_payload(request(max_tokens=10, tools=(TOOL,)), stream=True)
        assert set(payload) == {
            "model",
            "messages",
            "temperature",
            "stream",
            "max_tokens",
            "tools",
            "tool_choice",
        }
        assert "stream_options" not in payload

    def test_the_stream_flag_follows_the_call(self) -> None:
        assert build_chat_payload(request(), stream=True)["stream"] is True

    def test_tools_are_declared_as_functions_with_their_strict_schema(self) -> None:
        payload = build_chat_payload(request(tools=(TOOL,), tool_choice="none"), stream=False)
        assert payload["tools"] == [
            {
                "type": "function",
                "function": {
                    "name": "get_chart_snapshot",
                    "description": "Return canonical chart state.",
                    "parameters": SCHEMA,
                },
            }
        ]
        assert payload["tool_choice"] == "none"

    def test_no_tools_means_no_tool_fields(self) -> None:
        payload = build_chat_payload(request(), stream=False)
        assert "tools" not in payload and "tool_choice" not in payload

    def test_max_tokens_is_sent_only_when_set(self) -> None:
        assert build_chat_payload(request(max_tokens=64), stream=False)["max_tokens"] == 64
        assert "max_tokens" not in build_chat_payload(request(), stream=False)

    def test_an_assistant_tool_call_and_its_result_have_the_documented_shape(self) -> None:
        call = ToolCall("call_1", "get_chart_snapshot", '{"instrument_id": "x"}')
        assert message_to_wire(ChatMessage("assistant", None, (call,))) == {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "get_chart_snapshot",
                        "arguments": '{"instrument_id": "x"}',
                    },
                }
            ],
        }
        assert message_to_wire(ChatMessage("tool", "{}", tool_call_id="call_1")) == {
            "role": "tool",
            "tool_call_id": "call_1",
            "content": "{}",
        }

    def test_an_assistant_message_keeps_its_text_beside_its_calls(self) -> None:
        call = ToolCall("c", "n", "{}")
        wire = message_to_wire(ChatMessage("assistant", "let me look", (call,)))
        assert wire["content"] == "let me look" and len(wire["tool_calls"]) == 1

    def test_the_declaration_is_copied_not_shared(self) -> None:
        payload = build_chat_payload(request(tools=(TOOL,)), stream=False)
        payload["tools"][0]["function"]["parameters"]["required"] = []
        assert SCHEMA["required"] == ["instrument_id"]


# -- the response -------------------------------------------------------------------------------
class TestResponse:
    def test_a_normal_answer(self) -> None:
        response = parse_chat_response(good_body(), fallback_model="fallback")
        assert response.content == "hello" and response.tool_calls == ()
        assert response.finish_reason == "stop" and response.request_id == "chatcmpl-1"
        assert response.model == "served/model"
        assert response.usage == Usage(5, 2, 7)

    def test_the_model_the_server_names_is_the_one_reported(self) -> None:
        response = parse_chat_response(good_body(), fallback_model="fallback")
        assert response.reported_model == "served/model"

    def test_the_requested_model_stands_in_when_the_server_names_none(self) -> None:
        body = good_body()
        del body["model"]
        response = parse_chat_response(body, fallback_model="fallback")
        assert response.model == "fallback"
        assert response.reported_model is None  # nothing was reported, and that is recorded as such

    @pytest.mark.parametrize("name", [" ", "\t", 7, ["m"], {"id": "m"}, True])
    def test_a_model_name_that_is_not_text_is_not_a_name(self, name: object) -> None:
        body = good_body()
        body["model"] = name
        response = parse_chat_response(body, fallback_model="fallback")
        assert (response.model, response.reported_model) == ("fallback", None)

    def test_a_blank_model_name_from_the_server_is_not_a_name(self) -> None:
        body = good_body()
        body["model"] = ""
        response = parse_chat_response(body, fallback_model="fallback")
        assert (response.model, response.reported_model) == ("fallback", None)

    def test_a_null_tool_calls_list_is_an_answer_with_none(self) -> None:
        response = parse_chat_response(good_body(tool_calls=None), fallback_model="m")
        assert response.tool_calls == () and response.content == "hello"

    def test_a_missing_usage_is_none_and_not_zero(self) -> None:
        body = good_body()
        del body["usage"]
        assert parse_chat_response(body, fallback_model="m").usage is None

    def test_tool_calls_keep_their_arguments_as_raw_text(self) -> None:
        body = good_body(
            content=None,
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_chart_snapshot", "arguments": "{oops"},
                }
            ],
        )
        response = parse_chat_response(body, fallback_model="m")
        assert response.content is None
        assert response.tool_calls == (ToolCall("call_1", "get_chart_snapshot", "{oops"),)

    def test_the_models_reasoning_is_not_carried_anywhere(self) -> None:
        body = good_body(reasoning_content="SECRET CHAIN OF THOUGHT", reasoning="more")
        response = parse_chat_response(body, fallback_model="m")
        assert "SECRET CHAIN" not in repr(response) and "more" not in repr(response)

    @pytest.mark.parametrize(
        "body",
        [
            [],
            "text",
            {},
            {"choices": []},
            {"choices": "x"},
            {"choices": ["x"]},
            {"choices": [{}]},
            {"choices": [{"message": "x"}]},
        ],
    )
    def test_a_response_with_no_usable_choice_is_a_bad_response(self, body: object) -> None:
        with pytest.raises(ProviderError) as exc:
            parse_chat_response(body, fallback_model="m")
        bad(exc)

    @pytest.mark.parametrize(
        "message",
        [
            {"content": 5},
            {"content": ["a"]},
            {"content": "x", "tool_calls": "no"},
            {"content": None},
            {"content": None, "tool_calls": []},
            {"content": "x", "tool_calls": ["no"]},
            {"content": "x", "tool_calls": [{"id": "c", "type": "other", "function": {}}]},
            {
                "content": "x",
                "tool_calls": [
                    {"id": "c", "type": "other", "function": {"name": "n", "arguments": "{}"}}
                ],
            },
            {"content": "x", "tool_calls": [{"id": "c", "type": "function"}]},
            {"content": "x", "tool_calls": [{"id": "c", "type": "function", "function": "f"}]},
            {
                "content": "x",
                "tool_calls": [{"type": "function", "function": {"name": "n", "arguments": "{}"}}],
            },
            {
                "content": "x",
                "tool_calls": [
                    {"id": "", "type": "function", "function": {"name": "n", "arguments": "{}"}}
                ],
            },
            {
                "content": "x",
                "tool_calls": [{"id": "c", "type": "function", "function": {"arguments": "{}"}}],
            },
            {
                "content": "x",
                "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "", "arguments": "{}"}}
                ],
            },
            {
                "content": "x",
                "tool_calls": [
                    {
                        "id": "c",
                        "type": "function",
                        "function": {"name": "n", "arguments": {"a": 1}},
                    }
                ],
            },
            {
                "content": "x",
                "tool_calls": [{"id": "c", "type": "function", "function": {"name": "n"}}],
            },
        ],
    )
    def test_a_malformed_message_is_a_bad_response(self, message: dict[str, Any]) -> None:
        body = good_body()
        body["choices"][0]["message"] = {"role": "assistant", **message}
        with pytest.raises(ProviderError) as exc:
            parse_chat_response(body, fallback_model="m")
        bad(exc)

    @pytest.mark.parametrize(
        "usage",
        [
            "x",
            [],
            {"prompt_tokens": -1, "completion_tokens": 0, "total_tokens": 0},
            {"prompt_tokens": True, "completion_tokens": 0, "total_tokens": 0},
            {"prompt_tokens": "5", "completion_tokens": 0, "total_tokens": 0},
            {"prompt_tokens": 5, "completion_tokens": 0},
            {"prompt_tokens": 5.5, "completion_tokens": 0, "total_tokens": 0},
        ],
    )
    def test_malformed_usage_is_a_bad_response(self, usage: object) -> None:
        body = good_body()
        body["usage"] = usage
        with pytest.raises(ProviderError) as exc:
            parse_chat_response(body, fallback_model="m")
        bad(exc)

    def test_a_finish_reason_that_is_not_text_is_a_bad_response(self) -> None:
        body = good_body()
        body["choices"][0]["finish_reason"] = 3
        with pytest.raises(ProviderError) as exc:
            parse_chat_response(body, fallback_model="m")
        bad(exc)

    def test_zero_usage_is_a_real_usage(self) -> None:
        body = good_body()
        body["usage"] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        assert parse_chat_response(body, fallback_model="m").usage == Usage(0, 0, 0)

    def test_an_id_that_is_not_text_is_dropped(self) -> None:
        body = good_body()
        body["id"] = 5
        assert parse_chat_response(body, fallback_model="m").request_id is None


# -- streaming ----------------------------------------------------------------------------------
async def lines(*items: str) -> AsyncIterator[str]:
    for item in items:
        yield item


async def collect(source: AsyncIterator[str]) -> list[str]:
    return [data async for data in iter_sse_data(source)]


class TestServerSentEvents:
    async def test_each_event_is_its_data_payload(self) -> None:
        assert await collect(lines("data: one", "", "data: two", "")) == ["one", "two"]

    async def test_comments_and_other_fields_are_ignored(self) -> None:
        got = await collect(lines(": keep-alive", "event: message", "id: 7", "data: x", ""))
        assert got == ["x"]

    async def test_a_multi_line_event_is_joined_with_newlines(self) -> None:
        assert await collect(lines("data: a", "data: b", "")) == ["a\nb"]

    async def test_carriage_returns_are_handled(self) -> None:
        assert await collect(lines("data: x\r\n", "\r\n")) == ["x"]

    async def test_data_without_a_space_after_the_colon(self) -> None:
        assert await collect(lines("data:x", "")) == ["x"]

    async def test_a_final_event_with_no_blank_line_is_still_delivered(self) -> None:
        assert await collect(lines("data: last")) == ["last"]

    async def test_blank_lines_alone_deliver_nothing(self) -> None:
        assert await collect(lines("", "", ": c", "")) == []

    async def test_only_one_leading_space_is_removed(self) -> None:
        assert await collect(lines("data:  two", "")) == [" two"]


def event(**delta: Any) -> str:
    return json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})


class TestStreamEvents:
    def test_the_end_marker_is_none(self) -> None:
        assert parse_stream_data("[DONE]") is None
        assert parse_stream_data(" [DONE] ") is None

    def test_a_text_delta(self) -> None:
        assert parse_stream_data(event(content="Hel")) == LLMChunk(content="Hel")

    def test_continuation_pieces_carry_empty_ids_and_names_as_none(self) -> None:
        chunk = parse_stream_data(
            event(tool_calls=[{"index": 0, "id": "", "function": {"name": "", "arguments": "x"}}])
        )
        assert chunk == LLMChunk(tool_calls=(ToolCallDelta(0, None, None, "x"),))

    def test_a_piece_with_no_function_at_all_has_no_arguments(self) -> None:
        chunk = parse_stream_data(event(tool_calls=[{"index": 2}]))
        assert chunk == LLMChunk(tool_calls=(ToolCallDelta(2),))

    def test_the_model_a_stream_event_names_is_carried(self) -> None:
        data = json.dumps(
            {
                "model": "served/model",
                "choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": None}],
            }
        )
        assert parse_stream_data(data) == LLMChunk(content="Hi", model="served/model")

    def test_the_closing_usage_only_event_carries_the_model_too(self) -> None:
        data = json.dumps(
            {
                "model": "served/model",
                "choices": [],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
            }
        )
        assert parse_stream_data(data) == LLMChunk(usage=Usage(1, 2, 3), model="served/model")

    @pytest.mark.parametrize("name", ["", "  ", 3, None, ["m"]])
    def test_an_unusable_model_name_in_a_stream_event_is_no_name(self, name: object) -> None:
        data = json.dumps(
            {"model": name, "choices": [{"index": 0, "delta": {"content": "Hi"}}]},
        )
        assert parse_stream_data(data) == LLMChunk(content="Hi")

    def test_a_role_only_first_event_is_an_empty_chunk(self) -> None:
        assert parse_stream_data(event(role="assistant")) == LLMChunk()

    def test_a_finish_reason(self) -> None:
        data = json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        assert parse_stream_data(data) == LLMChunk(finish_reason="stop")

    def test_tool_call_pieces(self) -> None:
        first = parse_stream_data(
            event(tool_calls=[{"index": 0, "id": "c1", "function": {"name": "t", "arguments": ""}}])
        )
        later = parse_stream_data(
            event(tool_calls=[{"index": 0, "function": {"arguments": '{"a"'}}])
        )
        assert first == LLMChunk(tool_calls=(ToolCallDelta(0, "c1", "t", ""),))
        assert later == LLMChunk(tool_calls=(ToolCallDelta(0, None, None, '{"a"'),))

    def test_a_usage_only_event_has_no_choices(self) -> None:
        usage = {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}
        assert parse_stream_data(json.dumps({"choices": [], "usage": usage})) == LLMChunk(
            usage=Usage(1, 2, 3)
        )
        assert parse_stream_data(json.dumps({"usage": usage})) == LLMChunk(usage=Usage(1, 2, 3))

    def test_reasoning_text_is_dropped(self) -> None:
        chunk = parse_stream_data(event(content="a", reasoning_content="SECRET"))
        assert chunk == LLMChunk(content="a")

    @pytest.mark.parametrize(
        "data",
        [
            "not json",
            "[]",
            '"text"',
            json.dumps({"choices": "x"}),
            json.dumps({"choices": ["x"]}),
            json.dumps({"choices": [{"delta": "x"}]}),
            json.dumps({"choices": [{"delta": {"content": 5}}]}),
            json.dumps({"choices": [{"delta": {}, "finish_reason": 3}]}),
            json.dumps({"choices": [{"delta": {"tool_calls": "x"}}]}),
            json.dumps({"choices": [{"delta": {"tool_calls": ["x"]}}]}),
            json.dumps({"choices": [{"delta": {"tool_calls": [{"function": {}}]}}]}),
            json.dumps({"choices": [{"delta": {"tool_calls": [{"index": -1}]}}]}),
            json.dumps({"choices": [{"delta": {"tool_calls": [{"index": True}]}}]}),
            json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": "f"}]}}]}),
            json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": 5}]}}]}),
            json.dumps(
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": 5}}]}}]}
            ),
            json.dumps(
                {
                    "choices": [
                        {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 5}}]}}
                    ]
                }
            ),
            json.dumps({"usage": "x"}),
        ],
    )
    def test_a_malformed_event_is_a_bad_response(self, data: str) -> None:
        with pytest.raises(ProviderError) as exc:
            parse_stream_data(data)
        bad(exc)


class TestStreamAssembler:
    def test_text_pieces_are_joined(self) -> None:
        assembler = StreamAssembler("m")
        for piece in ("Hel", "lo", "!"):
            assembler.add(LLMChunk(content=piece))
        assembler.add(LLMChunk(finish_reason="stop", usage=Usage(1, 2, 3)))
        result = assembler.result()
        assert (result.content, result.finish_reason, result.usage) == (
            "Hello!",
            "stop",
            Usage(1, 2, 3),
        )
        assert result.model == "m" and result.tool_calls == ()

    def test_tool_call_arguments_are_joined_per_index_in_index_order(self) -> None:
        assembler = StreamAssembler("m")
        assembler.add(LLMChunk(tool_calls=(ToolCallDelta(1, "c2", "second", '{"b":'),)))
        assembler.add(LLMChunk(tool_calls=(ToolCallDelta(0, "c1", "first", '{"a":'),)))
        assembler.add(LLMChunk(tool_calls=(ToolCallDelta(0, None, None, "1}"),)))
        assembler.add(LLMChunk(tool_calls=(ToolCallDelta(1, None, None, "2}"),)))
        result = assembler.result()
        assert result.content is None
        assert result.tool_calls == (
            ToolCall("c1", "first", '{"a":1}'),
            ToolCall("c2", "second", '{"b":2}'),
        )

    def test_a_chunk_with_no_finish_or_usage_keeps_the_earlier_ones(self) -> None:
        assembler = StreamAssembler("m")
        assembler.add(LLMChunk(content="a", finish_reason="length", usage=Usage(1, 1, 2)))
        assembler.add(LLMChunk(content="b"))
        result = assembler.result()
        assert (result.finish_reason, result.usage) == ("length", Usage(1, 1, 2))

    def test_the_model_the_stream_names_is_the_one_reported(self) -> None:
        assembler = StreamAssembler("asked/model")
        assembler.add(LLMChunk(content="a", model="served/model"))
        assembler.add(LLMChunk(content="b"))  # a later event that does not name it changes nothing
        result = assembler.result()
        assert (result.model, result.reported_model) == ("served/model", "served/model")

    def test_the_last_model_a_stream_names_stands(self) -> None:
        assembler = StreamAssembler("asked/model")
        assembler.add(LLMChunk(content="a", model="first"))
        assembler.add(LLMChunk(content="b", model="second"))
        assert assembler.result().reported_model == "second"

    def test_a_stream_that_names_no_model_reports_none_and_keeps_the_requested_one(self) -> None:
        assembler = StreamAssembler("asked/model")
        assembler.add(LLMChunk(content="a"))
        result = assembler.result()
        assert (result.model, result.reported_model) == ("asked/model", None)

    def test_a_stream_with_nothing_in_it_is_a_bad_response(self) -> None:
        with pytest.raises(ProviderError) as exc:
            StreamAssembler("m").result()
        bad(exc)

    @pytest.mark.parametrize(
        "piece", [ToolCallDelta(0, None, "n", "{}"), ToolCallDelta(0, "c", None, "{}")]
    )
    def test_a_streamed_call_must_give_both_its_id_and_its_name(self, piece: ToolCallDelta) -> None:
        assembler = StreamAssembler("m")
        assembler.add(LLMChunk(tool_calls=(piece,)))
        with pytest.raises(ProviderError) as exc:
            assembler.result()
        bad(exc)
