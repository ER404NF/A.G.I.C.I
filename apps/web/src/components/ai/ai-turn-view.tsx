import type { JSX } from 'react'
import { splitAnswer } from '../../features/ai/answer-text'
import { type Turn, stepLabel } from '../../features/ai/turn-state'
import { citationAnchor } from '../../features/ai/citation-labels'
import { CitationCard } from './citation-card'

// One question and what came of it (M10.48): the tool steps (user-safe sentences only, M10.53), the
// answer with its markers shown as numbers, and the source cards. The text of the question and of
// the answer is rendered as text, never as markup.

function Answer({ turn }: { turn: Turn }): JSX.Element {
  const parts = splitAnswer(turn.answer, turn.citations)
  return (
    <p className="tp-wrap whitespace-pre-wrap text-tp-text">
      {parts.map((part, index) => {
        if (part.kind === 'text') return <span key={index}>{part.text}</span>
        if (part.kind === 'general') {
          return (
            <span key={index} className="text-tp-muted italic">
              (general knowledge)
            </span>
          )
        }
        return (
          <a
            key={index}
            href={`#${citationAnchor(turn.id, part.number)}`}
            aria-label={`Source ${part.number}`}
            className="tp-data text-tp-accent"
          >
            [{part.number}]
          </a>
        )
      })}
    </p>
  )
}

export function AiTurnView({ turn }: { turn: Turn }): JSX.Element {
  return (
    <li className="flex flex-col gap-2">
      <p className="tp-wrap max-w-[90%] self-end whitespace-pre-wrap rounded-tp-lg bg-tp-accent px-3 py-2 text-tp-on-accent">
        <span className="sr-only">You asked: </span>
        {turn.question}
      </p>
      <div className="flex flex-col gap-2 rounded-tp-lg border border-tp-line bg-tp-surface p-3">
        {turn.steps.length > 0 && (
          <ul
            aria-label="What the assistant checked"
            className="flex flex-col gap-0.5 text-sm text-tp-text-2"
          >
            {turn.steps.map((step) => (
              <li key={step.callId}>{stepLabel(step)}</li>
            ))}
          </ul>
        )}
        {turn.warnings.map((warning, index) => (
          <p key={index} role="status" className="text-sm text-tp-text-2">
            {warning.message}
          </p>
        ))}
        {turn.answer !== '' && <Answer turn={turn} />}
        {turn.insufficientEvidence && (
          <p className="text-sm text-tp-muted">
            This answer is a statement that the data was not enough, not a finding.
          </p>
        )}
        {turn.status === 'running' && turn.answer === '' && (
          <p role="status" className="text-sm text-tp-muted">
            Working…
          </p>
        )}
        {turn.status === 'stopped' && <p className="text-sm text-tp-muted">Stopped.</p>}
        {turn.failure && (
          <p role="alert" className="text-sm text-tp-danger">
            {turn.failure.message}
          </p>
        )}
        {turn.citations.length > 0 && (
          <ol aria-label="Sources" className="flex flex-col gap-1">
            {turn.citations.map((citation, index) => (
              <CitationCard
                key={citation.citation_id}
                citation={citation}
                number={index + 1}
                turnId={turn.id}
              />
            ))}
          </ol>
        )}
      </div>
    </li>
  )
}
