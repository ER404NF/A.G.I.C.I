"""The assistant orchestrator (M10.6, M10.8): the model is one component, this is the controller.

One turn is: the policy, the user's words and the tools the turn may use go to the provider;
whatever tool calls come back are validated, authorized and run by the application (never by the
model); their results go back as fenced data; and this repeats until the model answers or a bound is
hit. Everything the user sees is one of the events of M10.51, and everything kept is the
``RunRecord``.

What this layer decides, not the model:

* which tools exist for the turn: the registry, narrowed by the caller and, in point-in-time mode
  (``as_of``), to the tools that declare they honour it (M10.26, M10.27);
* how long the turn may last (120 s by default, M10.59) and how many tool rounds, calls and repeats
  it may make (M10.61); over the loop bound the model is told no more tools exist and must answer
  from what it has gathered, and if it will not it is a failure, never an invitation to keep going;
* what a failure is called: a provider that is down, slow, rate limited or cut off is
  ``AI_ASSISTANT_DEGRADED``, an unconfigured one ``AI_NOT_CONFIGURED``, and nothing ever switches to
  another provider on its own (M10.58);
* what the model is allowed to see of a tool result: only the serialized, size-checked result
  wrapped as external evidence, never an exception message, never a rejected call's offending value
  (M10.29).

Stopping (closing the stream or cancelling the task) closes the provider stream, runs no further
tool and records the run as CANCELLED with whatever had already happened (M10.52). The model's
hidden reasoning is not carried by any type here (M10.54).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from trading_platform.assistant import prompts
from trading_platform.assistant.context import (
    BUDGET_TOKENS,
    DEFAULT_OUTPUT_TOKENS,
    ContextTooLarge,
    fit,
)
from trading_platform.assistant.evidence import EvidenceLedger, Extractor
from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMChunk,
    LLMProvider,
    LLMRequest,
    ProviderError,
    ProviderErrorCode,
    ToolCall,
)
from trading_platform.assistant.providers.openai_wire import StreamAssembler
from trading_platform.assistant.runs import (
    CitationAdded,
    FailureCode,
    InMemoryRecorder,
    MessageCompleted,
    MessageDelta,
    RunEvent,
    RunFailed,
    RunRecord,
    RunRecorder,
    RunStarted,
    RunStatus,
    ToolCompleted,
    ToolRequested,
    ToolTraceEntry,
    TurnRequest,
    Warning,
    add_usage,
)
from trading_platform.assistant.tools.citable import EXTRACTORS
from trading_platform.assistant.tools.executor import Reason, rejection_content, run_tool_call
from trading_platform.assistant.tools.loop_guard import LoopGuard, ToolLoopExceeded
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry
from trading_platform.assistant.verifier import INSUFFICIENT_EVIDENCE, Citation, verify_answer
from trading_platform.core.clock import Clock, SystemClock

log = logging.getLogger("trading_platform.assistant")

UNVERIFIED_CODE = "AI_ANSWER_UNVERIFIED"
UNVERIFIED_MESSAGE = (
    "The drafted answer made claims that could not be tied to the data the tools returned, so it "
    "was withheld."
)
OFFER_TO_LOOK_UP = (
    "Ask about a specific instrument, time range, filing or news item and I will look it up "
    "with my tools."
)

TRIMMED_CODE = "AI_CONTEXT_TRIMMED"
TRIMMED_MESSAGE = (
    "Some earlier conversation or tool data was left out to fit the model's input limit, so the "
    "answer may not use all of it."
)
TOO_LARGE_MESSAGE = (
    "This question needs more data than one request can carry. Narrow it (a shorter time range, "
    "one instrument or fewer items) and ask again."
)

TURN_TIMEOUT_SECONDS = 120.0
FIRST_TOKEN_WARN_SECONDS = 10.0
TRACE_ARGUMENT_CHARS = 4000

_DEGRADED_CODES = frozenset(
    {
        ProviderErrorCode.UNAVAILABLE,
        ProviderErrorCode.TIMEOUT,
        ProviderErrorCode.RATE_LIMITED,
        ProviderErrorCode.STREAM_INTERRUPTED,
    }
)


class _TurnTimeout(Exception):
    """The turn's hard bound ran out."""


def failure_for(error: ProviderError) -> tuple[str, str]:
    """The run failure a provider error means, with a message that quotes nothing."""

    if error.code == ProviderErrorCode.UNCONFIGURED:
        return FailureCode.NOT_CONFIGURED, "The assistant is not connected to a model."
    if error.code in _DEGRADED_CODES:
        return (
            FailureCode.DEGRADED,
            "The assistant's model is unavailable right now. Nothing was changed; try again later.",
        )
    return (
        FailureCode.PROVIDER_ERROR,
        f"The model service refused or garbled the request ({error.code}).",
    )


@dataclass
class Orchestrator:
    provider: LLMProvider
    registry: ToolRegistry
    recorder: RunRecorder = field(default_factory=InMemoryRecorder)
    clock: Clock = field(default_factory=SystemClock)
    turn_timeout_seconds: float = TURN_TIMEOUT_SECONDS
    first_token_warn_seconds: float = FIRST_TOKEN_WARN_SECONDS
    monotonic: Callable[[], float] = time.monotonic
    new_guard: Callable[[], LoopGuard] = LoopGuard
    # what in each tool's result may be cited (the evidence ledger, M10.36-M10.37)
    extractors: Mapping[str, Extractor] = field(default_factory=lambda: EXTRACTORS)
    # check the answer against the ledger before the user sees it (M10.39-M10.40); the text is held
    # back until it passes, so nothing that is later withdrawn is ever shown
    require_grounding: bool = True
    # input tokens one request may weigh, by budget class (M10.31); tests may shrink them
    budgets: Mapping[str, int] = field(default_factory=lambda: BUDGET_TOKENS)

    async def run(self, request: TurnRequest) -> AsyncGenerator[RunEvent]:
        run_id = uuid.uuid4()
        ledger = EvidenceLedger(self.extractors)
        regenerated = False
        available = self.registry.available(as_of=request.as_of, allowed=request.allowed_tools)
        declarations = self.registry.declarations(available)
        record = RunRecord(
            run_id=run_id,
            user_id=request.principal.user_id,
            provider=self.provider.name,
            model=request.model,
            prompt_version=prompts.PROMPT_VERSION,
            registry_version=self.registry.version,
            registry_fingerprint=self.registry.fingerprint,
            as_of=request.as_of,
            started_at=self.clock.now(),
            tools_offered=tuple(sorted(available)),
            conversation_id=request.conversation_id,
            question=request.question,
            context_snapshot=None if request.workspace is None else request.workspace.to_json(),
        )
        # a run that is stopped from outside never reaches an assignment below: it stays CANCELLED
        status = RunStatus.CANCELLED
        deadline = self.monotonic() + self.turn_timeout_seconds

        def remaining() -> float:
            left = deadline - self.monotonic()
            if left <= 0:
                raise _TurnTimeout
            return left

        try:
            yield RunStarted(run_id)
            if not declarations:
                yield Warning(
                    "AI_NO_TOOLS",
                    "No tools are available in this mode, so the answer cannot use platform data.",
                )
            messages: list[ChatMessage] = [
                ChatMessage("system", prompts.system_policy(as_of=request.as_of)),
                *request.history,
                ChatMessage("user", request.question),
            ]
            context = ToolContext(
                request.principal,
                self.clock.now(),
                request.as_of,
                allowed_tools=available,
                workspace=request.workspace,
            )
            guard = self.new_guard()
            tools_on = bool(declarations)
            history_left = len(request.history)
            tool_names: dict[str, str] = {}  # tool call id -> tool, for a result left out
            try:
                while True:
                    # M10.32: estimate what is about to be sent and, over the budget, leave out the
                    # oldest conversation, then the oldest tool results; never half of a result
                    try:
                        fitted = fit(
                            messages,
                            declarations if tools_on else (),
                            budget=self.budgets[request.budget_class],
                            reserved_output=request.max_output_tokens or DEFAULT_OUTPUT_TOKENS,
                            history=history_left,
                            tool_names=tool_names,
                        )
                    except ContextTooLarge as exc:
                        log.warning("assistant run %s: %s", run_id, exc)
                        record.error_code = FailureCode.CONTEXT_TOO_LARGE
                        status = RunStatus.FAILED
                        yield RunFailed(FailureCode.CONTEXT_TOO_LARGE, TOO_LARGE_MESSAGE)
                        return
                    if fitted.trimmed:
                        messages[:] = fitted.messages
                        history_left -= fitted.history_dropped
                        record.history_dropped += fitted.history_dropped
                        record.results_omitted += len(fitted.withdrawn_calls)
                        # what the model can no longer see it may no longer cite
                        ledger.withdraw(fitted.withdrawn_calls)
                        yield Warning(TRIMMED_CODE, TRIMMED_MESSAGE)
                    llm_request = LLMRequest(
                        model=request.model,
                        messages=tuple(messages),
                        tools=declarations if tools_on else (),
                        max_tokens=request.max_output_tokens,
                    )
                    stream = self.provider.stream(llm_request)
                    assembler = StreamAssembler(request.model)
                    seen = False
                    try:
                        while True:
                            waiter: asyncio.Future[LLMChunk | None] = asyncio.ensure_future(
                                anext(stream, None)
                            )
                            try:
                                if not seen:
                                    wait = min(self.first_token_warn_seconds, remaining())
                                    done, _ = await asyncio.wait({waiter}, timeout=wait)
                                    if not done:
                                        yield Warning(
                                            "AI_SLOW_FIRST_TOKEN",
                                            "The model is slow to start answering.",
                                        )
                                if not waiter.done():
                                    done, _ = await asyncio.wait({waiter}, timeout=remaining())
                                    if not done:
                                        raise _TurnTimeout
                                chunk = waiter.result()
                            finally:
                                if not waiter.done():
                                    waiter.cancel()
                                    # let the cancelled read finish before the stream is closed:
                                    # a generator cannot be closed while a read is still inside it
                                    await asyncio.wait({waiter})
                                if not waiter.cancelled():
                                    waiter.exception()  # a failed read is dealt with by its owner
                            if chunk is None:
                                break
                            seen = True
                            assembler.add(chunk)
                            if chunk.content and not self.require_grounding:
                                yield MessageDelta(chunk.content)
                    finally:
                        await stream.aclose()
                    response = assembler.result()
                    reported = response.reported_model
                    if reported and reported not in record.reported_models:
                        record.reported_models.append(reported)
                        if reported != request.model:
                            log.warning(
                                "assistant run %s: asked %r, the provider reports %r",
                                run_id,
                                request.model,
                                reported,
                            )
                    record.usage = add_usage(record.usage, response.usage)
                    record.rounds += 1

                    if not response.tool_calls or not tools_on:
                        # an answer (any tool calls asked for after the tools were switched off
                        # are ignored: the model was told there are none)
                        if (response.content or "").strip():
                            text = response.content or ""
                            citations: tuple[Citation, ...] = ()
                            insufficient = False
                            if self.require_grounding:
                                check = verify_answer(text, ledger, as_of=request.as_of)
                                if not check.ok:
                                    record.rejected_drafts.append(text)
                                if not check.ok and not regenerated:
                                    # one more try, told exactly what was wrong (M10.39)
                                    regenerated = True
                                    record.regenerations += 1
                                    notice = prompts.regeneration_notice(check.problems)
                                    messages.append(ChatMessage("assistant", text))
                                    messages.append(
                                        ChatMessage("user", f"[application notice] {notice}")
                                    )
                                    continue
                                if check.ok:
                                    citations = check.citations
                                else:
                                    yield Warning(UNVERIFIED_CODE, UNVERIFIED_MESSAGE)
                                    text = f"{INSUFFICIENT_EVIDENCE} {OFFER_TO_LOOK_UP}"
                                    insufficient = True
                                yield MessageDelta(text)
                                for citation in citations:
                                    yield CitationAdded(citation)
                            record.answer = text
                            record.citations = citations
                            record.insufficient_evidence = insufficient
                            status = RunStatus.COMPLETED
                            yield MessageCompleted(
                                text, response.finish_reason, record.usage, citations, insufficient
                            )
                        elif response.tool_calls:
                            record.error_code = FailureCode.TOOL_LOOP
                            status = RunStatus.FAILED
                            yield RunFailed(
                                FailureCode.TOOL_LOOP,
                                "The assistant kept asking for tools and gave no answer.",
                            )
                        else:
                            record.error_code = FailureCode.PROVIDER_ERROR
                            status = RunStatus.FAILED
                            yield RunFailed(
                                FailureCode.PROVIDER_ERROR, "The model returned an empty answer."
                            )
                        return

                    messages.append(ChatMessage("assistant", response.content, response.tool_calls))
                    tool_names.update({call.id: call.name for call in response.tool_calls})
                    try:
                        guard.start_round(response.tool_calls)
                    except ToolLoopExceeded as exc:
                        yield Warning(exc.code, exc.reason)
                        for call in response.tool_calls:
                            note = rejection_content(
                                Reason.POLICY_VIOLATION, ("tool call limit reached",)
                            )
                            self._trace(
                                record,
                                call,
                                False,
                                Reason.POLICY_VIOLATION,
                                (),
                                0.0,
                                0,
                                None,
                                self.clock.now(),
                                self._version_of(call.name),
                                (),
                            )
                            messages.append(ChatMessage("tool", note, tool_call_id=call.id))
                        messages.append(
                            ChatMessage(
                                "user", f"[application notice] {prompts.no_more_tools_notice()}"
                            )
                        )
                        tools_on = False
                        continue

                    for call in response.tool_calls:
                        yield ToolRequested(call.id, call.name)
                        called_at = self.clock.now()
                        outcome = await self._run_tool(call, context, remaining())
                        digest = (
                            hashlib.sha256(outcome.content.encode()).hexdigest()
                            if outcome.ok
                            else None
                        )
                        shown = (
                            prompts.wrap_evidence(
                                call.name, self._tag(ledger, call, outcome.content)
                            )
                            if outcome.ok
                            else outcome.content
                        )
                        self._trace(
                            record,
                            call,
                            outcome.ok,
                            outcome.reason,
                            outcome.details,
                            outcome.duration_ms,
                            outcome.result_bytes,
                            digest,
                            called_at,
                            self._version_of(call.name),
                            ledger.shown_by(call.id),
                        )
                        yield ToolCompleted(
                            call.id,
                            call.name,
                            outcome.ok,
                            outcome.reason.value if outcome.reason else None,
                        )
                        messages.append(ChatMessage("tool", shown, tool_call_id=call.id))
            except _TurnTimeout:
                record.error_code = FailureCode.TURN_TIMEOUT
                status = RunStatus.FAILED
                yield RunFailed(
                    FailureCode.TURN_TIMEOUT,
                    "The assistant took too long and was stopped. Nothing was changed.",
                )
            except ProviderError as exc:
                code, message = failure_for(exc)
                record.error_code = code
                log.warning("assistant run %s failed: %s", run_id, exc.code)
                status = RunStatus.FAILED
                yield RunFailed(code, message)
            except Exception:
                record.error_code = FailureCode.INTERNAL
                log.exception("assistant run %s failed unexpectedly", run_id)
                status = RunStatus.FAILED
                yield RunFailed(FailureCode.INTERNAL, "The assistant failed. Nothing was changed.")
        finally:
            record.evidence = list(ledger.entries)
            record.finished_at = self.clock.now()
            record.status = status
            try:
                await asyncio.shield(self.recorder.save(record))
            except Exception:
                log.exception("assistant run %s could not be recorded", run_id)

    @staticmethod
    def _tag(ledger: EvidenceLedger, call: ToolCall, content: str) -> str:
        """The result with its cite ids. A result whose shape the extractor did not expect is shown
        as it is (and logged): the model then cannot cite it, which the verifier treats as no
        evidence, so a bug here makes the assistant less able, never less honest."""

        try:
            return ledger.tag(call.name, call.id, content)
        except Exception:
            log.exception("assistant tool result of %s could not be tagged for citation", call.name)
            return content

    async def _run_tool(self, call: ToolCall, context: ToolContext, left: float) -> Any:
        try:
            return await asyncio.wait_for(run_tool_call(self.registry, call, context), timeout=left)
        except TimeoutError:
            raise _TurnTimeout from None

    def _version_of(self, tool: str) -> str | None:
        spec = self.registry.get(tool)
        return None if spec is None else spec.version

    @staticmethod
    def _trace(
        record: RunRecord,
        call: ToolCall,
        ok: bool,
        reason: Reason | None,
        details: tuple[str, ...],
        duration_ms: float,
        result_bytes: int,
        digest: str | None,
        started_at: datetime,
        tool_version: str | None,
        evidence_ids: tuple[str, ...],
    ) -> None:
        record.tool_trace.append(
            ToolTraceEntry(
                call_id=call.id,
                tool=call.name,
                arguments=call.arguments[:TRACE_ARGUMENT_CHARS],
                ok=ok,
                reason=reason.value if reason else None,
                details=details,
                duration_ms=duration_ms,
                result_bytes=result_bytes,
                result_sha256=digest,
                arguments_sha256=hashlib.sha256(call.arguments.encode()).hexdigest(),
                started_at=started_at,
                tool_version=tool_version,
                evidence_ids=evidence_ids,
            )
        )


__all__ = ["Orchestrator", "failure_for"]
