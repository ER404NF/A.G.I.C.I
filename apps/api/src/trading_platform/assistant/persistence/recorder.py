"""Recording a finished run: the audit always, the conversation only for a delivered answer.

``PersistingRecorder`` is a ``RunRecorder`` (see ``assistant/runs.py``). It stores the run, its tool
calls and its evidence in one transaction, whatever the outcome. Then, for a COMPLETED run that
belongs to a conversation, it adds the question and the verified answer to that conversation in a
second transaction, so a conversation that was archived while the turn ran cannot lose the audit.
``CompositeRecorder`` runs several recorders (the log line and the database) and tries every one
even if an earlier one fails.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant.persistence.store import ConversationNotFound, ConversationStore
from trading_platform.assistant.runs import RunRecord, RunRecorder, RunStatus, citation_to_dict
from trading_platform.core.clock import Clock

log = logging.getLogger("trading_platform.assistant")


class PersistingRecorder:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._sessions = sessions
        self._clock = clock

    async def save(self, record: RunRecord) -> None:
        async with self._sessions() as session:
            await ConversationStore(session).save_run(record)
            await session.commit()
        if (
            record.status is RunStatus.COMPLETED
            and record.conversation_id is not None
            and record.answer.strip()
        ):
            try:
                async with self._sessions() as session:
                    await ConversationStore(session).append_exchange(
                        record.user_id,
                        record.conversation_id,
                        run_id=record.run_id,
                        question=record.question,
                        answer=record.answer,
                        citations=[citation_to_dict(c) for c in record.citations],
                        now=record.finished_at or self._clock.now(),
                    )
                    await session.commit()
            except ConversationNotFound:
                log.warning(
                    "assistant run %s answered a conversation that is no longer there",
                    record.run_id,
                )


class CompositeRecorder:
    def __init__(self, *recorders: RunRecorder) -> None:
        self._recorders = recorders

    async def save(self, record: RunRecord) -> None:
        failures: list[Exception] = []
        for recorder in self._recorders:
            try:
                await recorder.save(record)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise failures[0]
