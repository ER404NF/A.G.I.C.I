import { describe, expect, it } from 'vitest'
import type { AiStoredMessage } from '../../services/ai-conversations.service'
import { turnsFromMessages } from './stored-turns'

function message(seq: number, role: 'user' | 'assistant', content: string, citations = null) {
  return {
    message_id: `00000000-0000-0000-0000-00000000000${seq}`,
    seq,
    role,
    content,
    citations,
    run_id: role === 'assistant' ? '00000000-0000-0000-0000-0000000000aa' : null,
    created_at: '2026-10-31T00:00:00Z',
  } as AiStoredMessage
}

const CITATION = {
  citation_id: 'C1',
  evidence_id: 'E1',
  source_type: 'filing',
  source_object_id: 'filing:1',
  source_url: 'https://www.sec.gov/x.htm',
  locator: null,
  title: '10-K',
  publisher: 'SEC',
  published_at: null,
  first_observed_at: null,
}

describe('turnsFromMessages', () => {
  it('makes one completed turn of each question and its answer', () => {
    const turns = turnsFromMessages([
      message(1, 'user', 'What changed?'),
      message(2, 'assistant', 'Revenue rose [E1].', [CITATION] as never),
      message(3, 'user', 'And costs?'),
      message(4, 'assistant', 'Flat.'),
    ])
    expect(turns).toEqual([
      {
        id: 'stored-1',
        question: 'What changed?',
        status: 'completed',
        steps: [],
        warnings: [],
        answer: 'Revenue rose [E1].',
        citations: [CITATION],
        insufficientEvidence: false,
        failure: null,
      },
      {
        id: 'stored-3',
        question: 'And costs?',
        status: 'completed',
        steps: [],
        warnings: [],
        answer: 'Flat.',
        citations: [],
        insufficientEvidence: false,
        failure: null,
      },
    ])
  })

  it('puts messages in order whatever order they arrive in', () => {
    const turns = turnsFromMessages([
      message(4, 'assistant', 'Second answer.'),
      message(1, 'user', 'First?'),
      message(3, 'user', 'Second?'),
      message(2, 'assistant', 'First answer.'),
    ])
    expect(turns.map((t) => [t.question, t.answer])).toEqual([
      ['First?', 'First answer.'],
      ['Second?', 'Second answer.'],
    ])
  })

  it('has nothing for an empty conversation', () => {
    expect(turnsFromMessages([])).toEqual([])
  })

  it('leaves out a question that has no answer and an answer that has no question', () => {
    expect(turnsFromMessages([message(1, 'user', 'Alone?')])).toEqual([])
    expect(turnsFromMessages([message(1, 'assistant', 'Alone.')])).toEqual([])
    const turns = turnsFromMessages([
      message(1, 'assistant', 'Stray.'),
      message(2, 'user', 'Real?'),
      message(3, 'assistant', 'Real.'),
      message(4, 'user', 'Unanswered?'),
    ])
    expect(turns.map((t) => t.question)).toEqual(['Real?'])
  })

  it('pairs a question only with the answer that follows it', () => {
    const turns = turnsFromMessages([
      message(1, 'user', 'Asked twice?'),
      message(2, 'user', 'Real?'),
      message(3, 'assistant', 'Real answer.'),
      message(4, 'assistant', 'Stray answer.'),
    ])
    expect(turns.map((t) => [t.question, t.answer])).toEqual([['Real?', 'Real answer.']])
  })

  it('recognises the fixed statement for no verified data', () => {
    const turns = turnsFromMessages([
      message(1, 'user', 'q'),
      message(
        2,
        'assistant',
        "I don't have enough verified project data to answer that. Ask more.",
      ),
      message(3, 'user', 'q2'),
      message(4, 'assistant', 'A normal answer.'),
    ])
    expect(turns.map((t) => t.insufficientEvidence)).toEqual([true, false])
  })

  it('never turns text into anything but text', () => {
    const [turn] = turnsFromMessages([
      message(1, 'user', '<img src=x onerror=alert(1)>'),
      message(2, 'assistant', '<script>alert(2)</script>'),
    ])
    expect(turn?.question).toBe('<img src=x onerror=alert(1)>')
    expect(turn?.answer).toBe('<script>alert(2)</script>')
  })
})
