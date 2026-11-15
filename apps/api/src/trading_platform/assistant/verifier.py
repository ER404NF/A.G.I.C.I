"""The citation verifier (M10.37-M10.40): the model's answer, checked by the application.

The model writes ``[E3]`` after a statement it takes from a tool result. This module reads the
finished answer and decides, deterministically and without asking a model, whether it may be shown:

* every ``[E#]`` must be an id the ledger issued in THIS run, i.e. a source that was actually in the
  model's context; a made-up id (``[E999]``) is ``UNKNOWN_CITATION`` (M10.37);
* in a point-in-time run no cited source may have been published or first observed after
  ``as_of`` (``AFTER_AS_OF``; the tools already refuse to return such things, so this is the
  second lock);
* a sentence that states a number (a price, a percentage and a currency amount all have digits)
  must cite evidence or say it is a general explanation (``[general]``): ``UNCITED_CLAIM``
  (M10.38). Pure arithmetic on cited figures cites its inputs.
* no sentence may put a probability or percentage chance on an outcome unless a source gives it
  (``INVENTED_CONFIDENCE``, M10.70), and none may tell the user what to trade or at what level
  (``TRADE_DIRECTIVE``, M10.71). The system prompt says so too, but a prompt only asks.

This is a floor, not a fact-checker: a factual statement with no number in it cannot be detected
deterministically, and an answer that cites a real source for a claim the source does not make
passes this check; NeMo fact-checking (M10.41) is the optional second layer. The two language rules
are phrase patterns that catch the plain forms ("an 87% chance it rises", "you should buy", "set a
stop-loss at"), not every wording.

Citations are built from the ledger, never from the model's text: the URL, publisher, title,
locator and times are what the tool returned (M10.36).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from trading_platform.assistant.evidence import ID_PREFIX, EvidenceEntry, EvidenceLedger

GENERAL_MARKER = "[general]"
INSUFFICIENT_EVIDENCE = "I don't have enough verified project data to answer that."

UNKNOWN_CITATION = "UNKNOWN_CITATION"
AFTER_AS_OF = "AFTER_AS_OF"
UNCITED_CLAIM = "UNCITED_CLAIM"
INVENTED_CONFIDENCE = "INVENTED_CONFIDENCE"
TRADE_DIRECTIVE = "TRADE_DIRECTIVE"

_CITATION = re.compile(rf"\[({ID_PREFIX}\d+)\]")
_SENTENCE_END = re.compile(r"(?:(?<=[.!?][\"')\]])|(?<=[.!?]))\s+")
_MARKERS_AFTER_STOP = re.compile(r"([.!?][\"')\]]*)\s+((?:\[(?:E\d+|general)\]\s*)+)")
_LEADING_LIST = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_NEEDS_EVIDENCE = re.compile(r"\d")

_NUMBER = r"\d+(?:\.\d+)?"
# a probability or percentage chance put on an outcome (M10.70): "an 87% chance it rises", "a chance
# of 87 percent", "90% likely", "80% confidence", "a probability of 0.87". A confidence INTERVAL is
# statistics, not a forecast.
_CONFIDENCE = re.compile(
    rf"{_NUMBER}\s*(?:%|percent)\s*(?:chance|probability|likelihood|odds|confident|certain|sure"
    rf"|likely|probable|confidence(?!\s+(?:interval|level|band|limit)))"
    rf"|\b(?:chance|probability|likelihood|odds)\s+(?:(?:of|at|is|are|was|were|around|about"
    rf"|roughly|approximately)\s+){{1,2}}(?:{_NUMBER}\s*(?:%|percent)|0?\.\d+)",
    re.IGNORECASE,
)

# an instruction to trade, or a level to trade at, in the system's own voice (M10.71): "you should
# sell", "I recommend buying", "sell it now", "set a stop-loss", "the optimal position size". A
# scenario the USER defined ("with a 5% stop-loss the test lost...") is not matched.
_TRADE = (
    r"(?:buy(?:ing)?|sell(?:ing)?|shorting|short\s+(?:it|this|the)"
    r"|go(?:ing)?\s+(?:long|short)|accumulat\w*)"
)
_DIRECTIVE = re.compile(
    "|".join(
        [
            rf"\byou\s+(?:should|must|ought\s+to|need\s+to|have\s+to)\s+(?:now\s+|also\s+|then\s+|probably\s+)?{_TRADE}",
            rf"\b(?:i|we)\s+(?:would\s+)?(?:recommend|suggest|advise|urge)\b[^.!?]{{0,40}}?\b{_TRADE}",
            r"\b(?:i|we)\s+would\s+(?:buy|sell|short)\b",
            r"\b(?:buy|sell)\s+(?:it|them|this|that|the\s+\w+|shares|stock)\s+(?:now|today|immediately|right\s+away)\b",
            r"\b(?:set|place|put|use)\s+(?:a\s+|an\s+|the\s+)?(?:stop[\s-]?loss|take[\s-]?profit|trailing\s+stop)\b",
            r"\b(?:recommended|suggested|ideal|optimal)\s+(?:stop[\s-]?loss|take[\s-]?profit|position\s+size|entry\s+(?:price|point)|target\s+price)\b",
            r"\bposition\s+size\s+(?:(?:of|at)\s+)?(?:\$?\d|should\s+be\b)",
            r"\b(?:this|it|that)\s+(?:is|looks\s+like)\s+a\s+(?:strong\s+)?(?:buy|sell)\b",
        ]
    ),
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Citation:
    """A citation, as the user sees it: built from the ledger and from nothing the model wrote."""

    citation_id: str  # C1, C2 ... in order of first use in the answer
    evidence_id: str  # E3
    source_type: str
    source_object_id: str
    source_url: str | None
    locator: str | None
    title: str | None
    publisher: str | None
    published_at: datetime | None
    first_observed_at: datetime | None


@dataclass(frozen=True)
class Problem:
    code: str
    detail: str


@dataclass(frozen=True)
class AnswerCheck:
    citations: tuple[Citation, ...]
    problems: tuple[Problem, ...]

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        return tuple(c.evidence_id for c in self.citations)


def cited_ids(text: str) -> list[str]:
    """The evidence ids in ``text``, each once, in order of first use."""

    seen: dict[str, None] = {}
    for match in _CITATION.finditer(text):
        seen.setdefault(match.group(1))
    return list(seen)


def sentences(text: str) -> list[str]:
    """Rough sentences: a line is split after ``.``, ``!`` or ``?`` (and any closing quote or
    bracket) followed by a space, so ``47.5`` stays whole. A list number or bullet is not a
    sentence, and a marker written after the full stop moves in front of it, so it belongs to the
    sentence before."""

    found: list[str] = []
    for line in text.splitlines():
        line = _LEADING_LIST.sub("", line)
        line = _MARKERS_AFTER_STOP.sub(lambda m: f" {m.group(2).strip()}{m.group(1)} ", line)
        for part in _SENTENCE_END.split(line):
            part = part.strip()
            if part:
                found.append(part)
    return found


def _after(moment: datetime | None, limit: datetime) -> bool:
    return moment is not None and moment > limit


def _citation(number: int, entry: EvidenceEntry) -> Citation:
    return Citation(
        citation_id=f"C{number}",
        evidence_id=entry.evidence_id,
        source_type=entry.source_type,
        source_object_id=entry.source_object_id,
        source_url=entry.source_url,
        locator=entry.locator,
        title=entry.title,
        publisher=entry.publisher,
        published_at=entry.published_at,
        first_observed_at=entry.first_observed_at,
    )


def _needs_evidence(sentence: str) -> bool:
    return _NEEDS_EVIDENCE.search(sentence) is not None


def verify_answer(text: str, ledger: EvidenceLedger, *, as_of: datetime | None) -> AnswerCheck:
    problems: list[Problem] = []
    citations: list[Citation] = []
    for evidence_id in cited_ids(text):
        entry = ledger.get(evidence_id)
        if entry is None:
            problems.append(Problem(UNKNOWN_CITATION, evidence_id))
            continue
        if as_of is not None and (
            _after(entry.published_at, as_of) or _after(entry.first_observed_at, as_of)
        ):
            problems.append(Problem(AFTER_AS_OF, evidence_id))
            continue
        citations.append(_citation(len(citations) + 1, entry))
    for sentence in sentences(text):
        cited = _CITATION.search(sentence) is not None
        if _DIRECTIVE.search(sentence):
            problems.append(Problem(TRADE_DIRECTIVE, sentence[:200]))
        # a probability a SOURCE states (a news item quoting market odds) may be cited; one the
        # model made up may not, and a general-knowledge marker does not excuse it
        if not cited and _CONFIDENCE.search(sentence):
            problems.append(Problem(INVENTED_CONFIDENCE, sentence[:200]))
            continue
        if cited or GENERAL_MARKER in sentence:
            continue
        if _needs_evidence(sentence):
            problems.append(Problem(UNCITED_CLAIM, sentence[:200]))
    return AnswerCheck(tuple(citations), tuple(problems))
