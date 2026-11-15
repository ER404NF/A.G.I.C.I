"""M10.3: the provider contract's data. What cannot be a valid request, message or tool is refused
when it is built, so nothing malformed ever reaches a provider."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMRequest,
    ModelCapabilities,
    ProviderError,
    ProviderErrorCode,
    ToolCall,
    ToolDeclaration,
    TransientProviderError,
)

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}


def user(text: str = "hello") -> ChatMessage:
    return ChatMessage("user", text)


class TestToolDeclaration:
    def test_a_strict_object_schema_is_accepted(self) -> None:
        tool = ToolDeclaration("get_chart_snapshot", "Return the chart.", SCHEMA)
        assert tool.name == "get_chart_snapshot"

    @pytest.mark.parametrize("name", ["", "has space", "a.b", "x" * 65, "naïve", "a/b"])
    def test_a_name_outside_the_allowed_characters_is_refused(self, name: str) -> None:
        with pytest.raises(ValueError, match="tool name"):
            ToolDeclaration(name, "d", SCHEMA)

    @pytest.mark.parametrize("name", ["a", "a-b_c9", "x" * 64])
    def test_the_boundaries_of_a_name_are_accepted(self, name: str) -> None:
        assert ToolDeclaration(name, "d", SCHEMA).name == name

    def test_a_tool_needs_a_description(self) -> None:
        with pytest.raises(ValueError, match="description"):
            ToolDeclaration("t", "  ", SCHEMA)

    def test_the_parameters_are_an_object_schema(self) -> None:
        with pytest.raises(ValueError, match="JSON Schema object"):
            ToolDeclaration("t", "d", {"type": "array", "additionalProperties": False})

    @pytest.mark.parametrize("extra", [{}, {"additionalProperties": True}])
    def test_the_schema_must_refuse_unexpected_fields(self, extra: dict) -> None:  # type: ignore[type-arg]
        schema = {"type": "object", "properties": {}, **extra}
        with pytest.raises(ValueError, match="additionalProperties"):
            ToolDeclaration("t", "d", schema)


class TestChatMessage:
    def test_the_four_roles_build(self) -> None:
        call = ToolCall("c1", "echo", "{}")
        assert ChatMessage("system", "be careful").role == "system"
        assert ChatMessage("user", "hi").role == "user"
        assert ChatMessage("assistant", "hello").content == "hello"
        assert ChatMessage("assistant", None, (call,)).tool_calls == (call,)
        assert ChatMessage("tool", "result", tool_call_id="c1").tool_call_id == "c1"

    @pytest.mark.parametrize("role", ["system", "user"])
    @pytest.mark.parametrize("content", [None, "", "   "])
    def test_a_system_or_user_message_needs_text(self, role: str, content: str | None) -> None:
        with pytest.raises(ValueError, match="needs content"):
            ChatMessage(role, content)  # type: ignore[arg-type]

    def test_an_assistant_message_needs_content_or_calls(self) -> None:
        with pytest.raises(ValueError, match="content or tool calls"):
            ChatMessage("assistant")

    def test_an_assistant_message_with_empty_text_but_calls_is_fine(self) -> None:
        assert ChatMessage("assistant", "", (ToolCall("c", "n", "{}"),)).content == ""

    def test_only_an_assistant_message_carries_tool_calls(self) -> None:
        with pytest.raises(ValueError, match="only an assistant"):
            ChatMessage("user", "x", (ToolCall("c", "n", "{}"),))

    def test_a_tool_message_answers_a_call_with_a_result(self) -> None:
        with pytest.raises(ValueError, match="tool_call_id"):
            ChatMessage("tool", "result")
        with pytest.raises(ValueError, match="result as content"):
            ChatMessage("tool", None, tool_call_id="c1")

    def test_an_empty_tool_result_is_still_a_result(self) -> None:
        assert ChatMessage("tool", "", tool_call_id="c1").content == ""

    def test_only_a_tool_message_has_a_call_id(self) -> None:
        with pytest.raises(ValueError, match="only a tool message"):
            ChatMessage("user", "x", tool_call_id="c1")


class TestToolCall:
    def test_it_needs_an_id_and_a_name(self) -> None:
        with pytest.raises(ValueError, match="id"):
            ToolCall("", "n", "{}")
        with pytest.raises(ValueError, match="name"):
            ToolCall("c", "", "{}")

    def test_the_arguments_stay_the_models_own_text(self) -> None:
        assert ToolCall("c", "n", "{not json").arguments == "{not json"


class TestLLMRequest:
    def test_a_minimal_request_has_the_careful_defaults(self) -> None:
        request = LLMRequest("m", (user(),))
        assert (request.temperature, request.max_tokens, request.tool_choice) == (0.0, None, "auto")
        assert request.tools == ()

    @pytest.mark.parametrize("model", ["", "  "])
    def test_it_names_its_model(self, model: str) -> None:
        with pytest.raises(ValueError, match="names its model"):
            LLMRequest(model, (user(),))

    def test_it_needs_a_message(self) -> None:
        with pytest.raises(ValueError, match="at least one message"):
            LLMRequest("m", ())

    @pytest.mark.parametrize("temperature", [-0.01, 2.01, 5])
    def test_temperature_outside_zero_to_two_is_refused(self, temperature: float) -> None:
        with pytest.raises(ValueError, match="temperature"):
            LLMRequest("m", (user(),), temperature=temperature)

    @pytest.mark.parametrize("temperature", [0, 0.7, 2])
    def test_temperature_inside_the_range_is_accepted(self, temperature: float) -> None:
        assert LLMRequest("m", (user(),), temperature=temperature).temperature == temperature

    @pytest.mark.parametrize("tokens", [0, -1])
    def test_max_tokens_is_at_least_one(self, tokens: int) -> None:
        with pytest.raises(ValueError, match="max_tokens"):
            LLMRequest("m", (user(),), max_tokens=tokens)

    def test_one_token_is_allowed(self) -> None:
        assert LLMRequest("m", (user(),), max_tokens=1).max_tokens == 1

    def test_tool_names_are_unique(self) -> None:
        tool = ToolDeclaration("t", "d", SCHEMA)
        with pytest.raises(ValueError, match="unique"):
            LLMRequest("m", (user(),), tools=(tool, tool))


class TestErrorsAndCapabilities:
    def test_an_error_carries_a_code_a_message_and_whether_to_retry(self) -> None:
        error = ProviderError(ProviderErrorCode.AUTH, "rejected", status_code=401)
        assert str(error) == "PROVIDER_AUTH: rejected"
        assert (error.code, error.retryable, error.status_code) == ("PROVIDER_AUTH", False, 401)

    def test_a_transient_error_is_retryable_and_remembers_retry_after(self) -> None:
        error = TransientProviderError(
            ProviderErrorCode.RATE_LIMITED, "slow down", status_code=429, retry_after_seconds=3.0
        )
        assert error.retryable is True and error.retry_after_seconds == 3.0
        assert isinstance(error, ProviderError)

    def test_capabilities_are_a_claim_until_they_have_been_checked(self) -> None:
        claimed = ModelCapabilities("p", "m", tool_calling=True)
        assert claimed.verified is False
        tested = ModelCapabilities("p", "m", tool_calling=True, checked_at=datetime.now(UTC))
        assert tested.verified is True
