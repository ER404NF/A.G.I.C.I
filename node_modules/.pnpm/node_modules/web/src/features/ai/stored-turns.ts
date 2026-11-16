import type { AiStoredMessage } from '../../services/ai-conversations.service'
import type { Turn } from './turn-state'

// A stored conversation as the panel's turns (M10.43). A stored exchange is a question and the
// verified answer that was delivered for it, with the citations the user was shown; nothing was
// stored for a turn that failed or was stopped, so every turn here is a completed one.

// The server's fixed statement when it had no verified data to answer from (ADR-0058). The
// "insufficient evidence" flag is not stored with the message, so a reloaded answer is recognised
// by the statement itself.
const INSUFFICIENT_PREFIX = "I don't have enough verified project data"

export function turnsFromMessages(messages: readonly AiStoredMessage[]): Turn[] {
  const ordered = [...messages].sort((a, b) => a.seq - b.seq)
  const turns: Turn[] = []
  for (let index = 0; index + 1 < ordered.length; index += 1) {
    const question = ordered[index]
    const answer = ordered[index + 1]
    if (question?.role !== 'user' || answer?.role !== 'assistant') continue
    turns.push({
      id: `stored-${question.seq}`,
      question: question.content,
      status: 'completed',
      steps: [],
      warnings: [],
      answer: answer.content,
      citations: answer.citations ?? [],
      insufficientEvidence: answer.content.startsWith(INSUFFICIENT_PREFIX),
      failure: null,
    })
    index += 1
  }
  return turns
}
