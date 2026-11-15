"""What a turn is, what it streams and what is kept of it (M10.6, M10.51, M10.52, M10.54, M10.57).

The events are exactly the ones M10.51 names, so the browser (later) learns of a turn only through
them; the model's hidden reasoning has no event and no field. ``RunRecord`` is the audit trail the
spec says is enough (the tool trace, the evidence, the final answer, the decisions) together with
everything needed to reproduce which assistant ran: provider, model, prompt version, tool registry
version and fingerprint (M10.57). A cancelled run keeps what had already happened (M10.52).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from trading_platform.assistant.context import BUDGET_TOKENS, FAST_ANALYSIS
from trading_platform.assistant.evidence import EvidenceEntry
from trading_platform.assistant.providers.base import ChatMessage, Usage
from trading_platform.assistant.tools.registry import Principal
from trading_platform.assistant.verifier import Citation
from trading_platform.assistant.workspace import WorkspaceSnapshot

MAX_QUESTION_CHARS = 8000  # an inference, not a spec number: a question is not a document


class RunStatus(StrEnum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class FailureCode:
    """Why a run failed, as a closed set (M10.58, M10.59, M10.61)."""

    NOT_CONFIGURED = "AI_NOT_CONFIGURED"
    DEGRADED = "AI_ASSISTANT_DEGRADED"
    PROVIDER_ERROR = "AI_PROVIDER_ERROR"
    TURN_TIMEOUT = "AI_TURN_TIMEOUT"
    TOOL_LOOP = "AI_TOOL_LOOP"
    CONTEXT_TOO_LARGE = "AI_CONTEXT_TOO_LARGE"
    CANCELLED = "AI_RUN_CANCELLED"
    INTERNAL = "AI_INTERNAL_ERROR"


@dataclass(frozen=True)
class TurnRequest:
    """One user turn. ``as_of`` switches on point-in-time mode (M10.26); ``allowed_tools`` narrows
    the registry for this turn. The history is earlier user and assistant text only."""

    question: str
    principal: Principal
    model: str
    as_of: datetime | None = None
    allowed_tools: frozenset[str] | None = None
    history: tuple[ChatMessage, ...] = ()
    max_output_tokens: int | None = None
    # the stored conversation this turn belongs to; its earlier messages are loaded by the server
    conversation_id: uuid.UUID | None = None
    # how much one request to the model may weigh (M10.31); the default is the fast class
    budget_class: str = FAST_ANALYSIS
    # the chart the user is looking at, as the server built it (never the browser's own words)
    workspace: WorkspaceSnapshot | None = None

    def __post_init__(self) -> None:
        if not self.question.strip():
            raise ValueError("a turn needs a question")
        if len(self.question) > MAX_QUESTION_CHARS:
            raise ValueError(f"a question is at most {MAX_QUESTION_CHARS} characters")
        if not self.model.strip():
            raise ValueError("a turn names its model")
        if self.budget_class not in BUDGET_TOKENS:
            raise ValueError(f"{self.budget_class!r} is not a context budget class")
        if self.as_of is not None and self.as_of.tzinfo is None:
            raise ValueError("as_of must include a time zone")
        for message in self.history:
            if message.role not in ("user", "assistant") or message.tool_calls:
                raise ValueError("history is earlier user and assistant text only")
            if not (message.content or "").strip():
                raise ValueError("a history message needs text")


# -- the events of M10.51 -----------------------------------------------------------------------
@dataclass(frozen=True)
class RunStarted:
    run_id: uuid.UUID
    type: str = "run.started"


@dataclass(frozen=True)
class MessageDelta:
    text: str
    type: str = "message.delta"


@dataclass(frozen=True)
class ToolRequested:
    call_id: str
    tool: str
    type: str = "tool.requested"


@dataclass(frozen=True)
class ToolCompleted:
    call_id: str
    tool: str
    ok: bool
    reason: str | None = None
    type: str = "tool.completed"


@dataclass(frozen=True)
class Warning:  # noqa: A001 - the event is named "warning" by M10.51
    code: str
    message: str
    type: str = "warning"


@dataclass(frozen=True)
class MessageCompleted:
    """The answer the user may read. ``citations`` are built from the evidence ledger, never from
    the model's own words (M10.36); ``insufficient_evidence`` says the drafted answer could not be
    tied to the data the tools returned and was replaced by the fixed statement (M10.40)."""

    content: str
    finish_reason: str | None
    usage: Usage | None
    citations: tuple[Citation, ...] = ()
    insufficient_evidence: bool = False
    type: str = "message.completed"


@dataclass(frozen=True)
class CitationAdded:
    """A source the finished answer cites, announced once the answer has been verified (M10.51)."""

    citation: Citation
    type: str = "citation.added"


@dataclass(frozen=True)
class RunFailed:
    code: str
    message: str
    type: str = "run.failed"


RunEvent = (
    RunStarted
    | MessageDelta
    | ToolRequested
    | ToolCompleted
    | Warning
    | CitationAdded
    | MessageCompleted
    | RunFailed
)


def citation_to_dict(citation: Citation) -> dict[str, Any]:
    def moment(value: datetime | None) -> str | None:
        return None if value is None else value.isoformat().replace("+00:00", "Z")

    return {
        "citation_id": citation.citation_id,
        "evidence_id": citation.evidence_id,
        "source_type": citation.source_type,
        "source_object_id": citation.source_object_id,
        "source_url": citation.source_url,
        "locator": citation.locator,
        "title": citation.title,
        "publisher": citation.publisher,
        "published_at": moment(citation.published_at),
        "first_observed_at": moment(citation.first_observed_at),
    }


def event_to_dict(event: RunEvent) -> dict[str, Any]:
    """The JSON form of an event, the one the browser stream will carry."""

    body: dict[str, Any] = {"type": event.type}
    match event:
        case RunStarted(run_id=run_id):
            body["run_id"] = str(run_id)
        case MessageDelta(text=text):
            body["text"] = text
        case ToolRequested(call_id=call_id, tool=tool):
            body.update(call_id=call_id, tool=tool)
        case ToolCompleted(call_id=call_id, tool=tool, ok=ok, reason=reason):
            body.update(call_id=call_id, tool=tool, ok=ok, reason=reason)
        case Warning(code=code, message=message):
            body.update(code=code, message=message)
        case CitationAdded(citation=citation):
            body["citation"] = citation_to_dict(citation)
        case MessageCompleted(
            content=content,
            finish_reason=finish,
            usage=usage,
            citations=citations,
            insufficient_evidence=insufficient,
        ):
            body.update(
                content=content,
                finish_reason=finish,
                citations=[citation_to_dict(c) for c in citations],
                insufficient_evidence=insufficient,
                usage=None
                if usage is None
                else {
                    "prompt_tokens": usage.prompt_tokens,
                    "completion_tokens": usage.completion_tokens,
                    "total_tokens": usage.total_tokens,
                },
            )
        case RunFailed(code=code, message=message):
            body.update(code=code, message=message)
    return body


# -- what is kept -------------------------------------------------------------------------------
@dataclass(frozen=True)
class ToolTraceEntry:
    call_id: str
    tool: str
    arguments: str
    ok: bool
    reason: str | None
    details: tuple[str, ...]
    duration_ms: float
    result_bytes: int
    result_sha256: str | None
    # for the audit (M10.65): the arguments are kept as a hash, with the call's time, the tool's
    # version and the evidence ids its result carried
    arguments_sha256: str = ""
    started_at: datetime | None = None
    tool_version: str | None = None
    evidence_ids: tuple[str, ...] = ()


@dataclass
class RunRecord:
    run_id: uuid.UUID
    user_id: uuid.UUID
    provider: str
    model: str
    prompt_version: str
    registry_version: str
    registry_fingerprint: str
    as_of: datetime | None
    started_at: datetime
    finished_at: datetime | None = None
    status: RunStatus | None = None
    error_code: str | None = None
    tools_offered: tuple[str, ...] = ()
    tool_trace: list[ToolTraceEntry] = field(default_factory=list)
    rounds: int = 0
    answer: str = ""
    usage: Usage | None = None
    # the model names the provider reported answering, in the order first seen (M10.57); empty when
    # it never said. One unlike ``model`` means the endpoint changed what is behind a name.
    reported_models: list[str] = field(default_factory=list)
    # what the model was shown to cite, what the answer cited, and what the application decided
    evidence: list[EvidenceEntry] = field(default_factory=list)
    citations: tuple[Citation, ...] = ()
    regenerations: int = 0
    insufficient_evidence: bool = False
    rejected_drafts: list[str] = field(default_factory=list)
    # what the context budget made the application leave out of a request (M10.32)
    history_dropped: int = 0
    results_omitted: int = 0
    # what a stored conversation needs: where the turn belongs, what was asked and the chart the
    # server built for it (M10.43, M10.47); the question is never logged (see ``LogRecorder``)
    conversation_id: uuid.UUID | None = None
    question: str = ""
    context_snapshot: dict[str, Any] | None = None


class RunRecorder(Protocol):
    async def save(self, record: RunRecord) -> None: ...


@dataclass
class InMemoryRecorder:
    """Keeps records in a list: for tests, and until runs are persisted with conversations."""

    records: list[RunRecord] = field(default_factory=list)

    async def save(self, record: RunRecord) -> None:
        self.records.append(record)


def add_usage(total: Usage | None, more: Usage | None) -> Usage | None:
    if more is None:
        return total
    if total is None:
        return more
    return Usage(
        total.prompt_tokens + more.prompt_tokens,
        total.completion_tokens + more.completion_tokens,
        total.total_tokens + more.total_tokens,
    )
