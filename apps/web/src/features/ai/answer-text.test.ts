import { describe, expect, it } from 'vitest'
import type { AiCitation } from '../../api/ai-events'
import { splitAnswer } from './answer-text'

function cite(evidence: string): AiCitation {
  return {
    citation_id: `C-${evidence}`,
    evidence_id: evidence,
    source_type: 'filing',
    source_object_id: `o-${evidence}`,
    source_url: null,
    locator: null,
    title: `Title ${evidence}`,
    publisher: null,
    published_at: null,
    first_observed_at: null,
  }
}

describe('splitAnswer', () => {
  it('returns plain text as one part', () => {
    expect(splitAnswer('Nothing to cite here.', [])).toEqual([
      { kind: 'text', text: 'Nothing to cite here.' },
    ])
  })

  it('returns nothing for an empty answer', () => {
    expect(splitAnswer('', [])).toEqual([])
  })

  it('numbers a source marker by the order of the citations', () => {
    const citations = [cite('E3'), cite('E1')]
    const parts = splitAnswer('Revenue was 95 [E3] and costs fell [E1].', citations)
    expect(parts).toEqual([
      { kind: 'text', text: 'Revenue was 95 ' },
      { kind: 'source', number: 1, citation: citations[0] },
      { kind: 'text', text: ' and costs fell ' },
      { kind: 'source', number: 2, citation: citations[1] },
      { kind: 'text', text: '.' },
    ])
  })

  it('shows the same source with the same number each time', () => {
    const citations = [cite('E1')]
    const numbers = splitAnswer('A [E1] B [E1]', citations)
      .filter((p) => p.kind === 'source')
      .map((p) => p.number)
    expect(numbers).toEqual([1, 1])
  })

  it('marks general knowledge', () => {
    expect(splitAnswer('RSI runs from 0 to 100 [general].', [])).toEqual([
      { kind: 'text', text: 'RSI runs from 0 to 100 ' },
      { kind: 'general' },
      { kind: 'text', text: '.' },
    ])
  })

  it('leaves a marker it cannot match exactly as written', () => {
    expect(splitAnswer('Maybe [E9] and [E1].', [cite('E1')])).toEqual([
      { kind: 'text', text: 'Maybe [E9] and ' },
      { kind: 'source', number: 1, citation: cite('E1') },
      { kind: 'text', text: '.' },
    ])
  })

  it.each(['[e1]', '[E]', '[E1a]', '[ E1 ]', 'E1', '[general ]', '[General]'])(
    'does not treat %s as a marker',
    (text) => {
      expect(splitAnswer(`See ${text} here`, [cite('E1')])).toEqual([
        { kind: 'text', text: `See ${text} here` },
      ])
    },
  )

  it('keeps markup in the answer as plain text', () => {
    const answer = '<img src=x onerror=alert(1)> **bold** [E1]'
    const parts = splitAnswer(answer, [cite('E1')])
    expect(parts[0]).toEqual({ kind: 'text', text: '<img src=x onerror=alert(1)> **bold** ' })
  })

  it('handles markers at the very start and end', () => {
    const parts = splitAnswer('[E1]x[E1]', [cite('E1')])
    expect(parts.map((p) => p.kind)).toEqual(['source', 'text', 'source'])
  })
})
