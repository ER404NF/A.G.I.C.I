import type { AiCitation } from '../../api/ai-events'

// The answer is the model's prose with markers in it: `[E3]` after a statement taken from a source,
// `[general]` after one that is general knowledge (M10.37-M10.38). The page shows a marker as the
// number of the source card it points to; a marker it cannot match is shown as written, never
// guessed at. The markers are text of the answer, so nothing here is ever treated as markup.

export type AnswerPart =
  | { kind: 'text'; text: string }
  | { kind: 'source'; number: number; citation: AiCitation }
  | { kind: 'general' }

const MARKER = /\[(E\d+|general)\]/g

export function splitAnswer(answer: string, citations: readonly AiCitation[]): AnswerPart[] {
  const sources = new Map(
    citations.map(
      (citation, index) => [citation.evidence_id, { number: index + 1, citation }] as const,
    ),
  )
  const parts: AnswerPart[] = []
  let last = 0
  const push = (text: string) => {
    if (text === '') return
    const previous = parts[parts.length - 1]
    if (previous?.kind === 'text') previous.text += text
    else parts.push({ kind: 'text', text })
  }
  for (const match of answer.matchAll(MARKER)) {
    const index = match.index ?? 0
    push(answer.slice(last, index))
    last = index + match[0].length
    const key = match[1] ?? ''
    if (key === 'general') {
      parts.push({ kind: 'general' })
      continue
    }
    const source = sources.get(key)
    if (source === undefined) push(match[0])
    else parts.push({ kind: 'source', ...source })
  }
  push(answer.slice(last))
  return parts
}
