"""The evidence ledger: what the model may cite and what each citation stands for (M10.36-M10.37).

Tool results are the only evidence the assistant has. As each result is shown to the model, every
citable thing in it (a news item, a filing, a reported figure, an indicator series, a drawing, the
bars of a range ...) is given an opaque id, ``E1``, ``E2`` ..., written into the result next to the
thing as ``"cite": "E7"``. The model is told to cite only ids it was given; it never sees, writes
or invents a URL: a citation's source URL, publisher, title, locator and times come from the
ledger, which took them from the tool result and nothing else (M10.36).

The ledger is per run. It records what was SHOWN, so "the cited source was actually in the model's
context" (M10.39) is a lookup, and it keeps a SHA-256 of each cited object as the model saw it, so
what a citation stood for can be proved later. The same thing seen twice (two calls returning the
same news item) keeps its first id.

When the context budget leaves a tool result out of a request (``context.py``), the ids that only
that result carried are WITHDRAWN: the model can no longer see what they stand for, so it may not
cite them. An id is never reused, so a withdrawn id can never come to mean something else.

Which things in a result are citable is each tool's own knowledge (``tools/citable.py``); this
module knows nothing about any tool.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

CITE_KEY = "cite"
ID_PREFIX = "E"

Path = tuple[str | int, ...]


@dataclass(frozen=True)
class Citable:
    """One citable thing in a tool result, as the tool describes it."""

    path: Path  # where the object sits in the result body (() is the body itself)
    source_type: str
    source_object_id: str
    title: str | None = None
    publisher: str | None = None
    source_url: str | None = None
    locator: str | None = None
    published_at: datetime | None = None
    first_observed_at: datetime | None = None


Extractor = Callable[[Mapping[str, Any]], list[Citable]]


@dataclass(frozen=True)
class EvidenceEntry:
    """A ledger row: the id the model was given and what it stands for."""

    evidence_id: str
    tool: str
    call_id: str
    source_type: str
    source_object_id: str
    title: str | None
    publisher: str | None
    source_url: str | None
    locator: str | None
    published_at: datetime | None
    first_observed_at: datetime | None
    sha256: str  # of the cited object exactly as it was shown (before the cite tag was added)


class EvidenceError(ValueError):
    """A tool result does not have the shape its tool said it has: a bug, not a model error."""


def _digest(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _at(body: Any, path: Path) -> Any:
    node = body
    for step in path:
        try:
            node = node[step]
        except (KeyError, IndexError, TypeError) as exc:
            raise EvidenceError(f"no object at {list(path)}") from exc
    return node


@dataclass
class EvidenceLedger:
    """The citable things shown to the model during one run."""

    extractors: Mapping[str, Extractor]
    _entries: dict[str, EvidenceEntry] = field(default_factory=dict)
    _by_object: dict[tuple[str, str], str] = field(default_factory=dict)
    _shown_in: dict[str, frozenset[str]] = field(default_factory=dict)  # id -> calls showing it
    _issued: int = 0  # ids ever handed out (a withdrawn id is not handed out again)

    @property
    def entries(self) -> tuple[EvidenceEntry, ...]:
        return tuple(self._entries.values())

    def get(self, evidence_id: str) -> EvidenceEntry | None:
        return self._entries.get(evidence_id)

    def tag(self, tool: str, call_id: str, content: str) -> str:
        """``content`` (a tool result as JSON text) with a ``cite`` id written next to every citable
        thing in it; the ledger learns what each id stands for. A tool with no extractor yields
        nothing citable, and its content is returned as it is."""

        extractor = self.extractors.get(tool)
        if extractor is None:
            return content
        body = json.loads(content)
        citables = extractor(body)
        if not citables:
            return content
        # take every digest before any tag is written, so a parent's digest is of what was shown
        shown = [(c, _digest(_at(body, c.path))) for c in citables]
        # the ledger changes only if the whole result could be tagged: an id the model was never
        # shown must never be valid
        entries = dict(self._entries)
        by_object = dict(self._by_object)
        shown_in = dict(self._shown_in)
        issued = self._issued
        for citable, digest in shown:
            key = (citable.source_type, citable.source_object_id)
            evidence_id = by_object.get(key)
            if evidence_id is None:
                issued += 1
                evidence_id = f"{ID_PREFIX}{issued}"
                by_object[key] = evidence_id
                entries[evidence_id] = EvidenceEntry(
                    evidence_id=evidence_id,
                    tool=tool,
                    call_id=call_id,
                    source_type=citable.source_type,
                    source_object_id=citable.source_object_id,
                    title=citable.title,
                    publisher=citable.publisher,
                    source_url=citable.source_url,
                    locator=citable.locator,
                    published_at=citable.published_at,
                    first_observed_at=citable.first_observed_at,
                    sha256=digest,
                )
            target = _at(body, citable.path)
            if not isinstance(target, dict):
                raise EvidenceError(f"the object at {list(citable.path)} is not a mapping")
            target[CITE_KEY] = evidence_id
            shown_in[evidence_id] = shown_in.get(evidence_id, frozenset()) | {call_id}
        self._entries, self._by_object = entries, by_object
        self._shown_in, self._issued = shown_in, issued
        return json.dumps(body, ensure_ascii=True, sort_keys=True, separators=(",", ":"))

    def shown_by(self, call_id: str) -> tuple[str, ...]:
        """The ids the result of this tool call carried, in the order they were issued."""

        return tuple(
            evidence_id
            for evidence_id in self._entries
            if call_id in self._shown_in.get(evidence_id, frozenset())
        )

    def withdraw(self, call_ids: Iterable[str]) -> tuple[str, ...]:
        """The results of these tool calls are no longer in the model's context. An id that no
        other result still carries stops being valid; the ids withdrawn are returned."""

        gone = frozenset(call_ids)
        withdrawn: list[str] = []
        for evidence_id in list(self._entries):
            remaining = self._shown_in.get(evidence_id, frozenset()) - gone
            if remaining:
                self._shown_in[evidence_id] = remaining
                continue
            entry = self._entries.pop(evidence_id)
            self._by_object.pop((entry.source_type, entry.source_object_id), None)
            self._shown_in.pop(evidence_id, None)
            withdrawn.append(evidence_id)
        return tuple(withdrawn)
