import { describe, expect, it } from 'vitest'
import type { AiCitation, AiEvent } from '../../api/ai-events'
import {
  INITIAL,
  type ConversationState,
  type ToolStep,
  isRunning,
  reduce,
  stepLabel,
} from './turn-state'

const CITATION: AiCitation = {
  citation_id: 'C1',
  evidence_id: 'E1',
  source_type: 'news_item',
  source_object_id: 'news:1@1',
  source_url: null,
  locator: null,
  title: 'A headline',
  publisher: 'Reuters',
  published_at: null,
  first_observed_at: null,
}

function ask(state: ConversationState = INITIAL, id = 't1', question = 'How is it?') {
  return reduce(state, { type: 'ask', id, question })
}

function feed(state: ConversationState, id: string, ...events: AiEvent[]) {
  return events.reduce((s, event) => reduce(s, { type: 'event', id, event }), state)
}

describe('a new turn', () => {
  it('starts running with nothing in it', () => {
    const state = ask()
    expect(state.turns).toEqual([
      {
        id: 't1',
        question: 'How is it?',
        status: 'running',
        steps: [],
        warnings: [],
        answer: '',
        citations: [],
        insufficientEvidence: false,
        failure: null,
      },
    ])
    expect(isRunning(state)).toBe(true)
  })

  it('goes after the earlier ones, which are left alone', () => {
    const state = ask(feed(ask(), 't1', completed('First.')), 't2', 'Second?')
    expect(state.turns.map((t) => [t.id, t.status])).toEqual([
      ['t1', 'completed'],
      ['t2', 'running'],
    ])
  })
})

function completed(
  content: string,
  over: Partial<Extract<AiEvent, { type: 'message.completed' }>> = {},
): AiEvent {
  return {
    type: 'message.completed',
    content,
    finish_reason: 'stop',
    citations: [],
    insufficient_evidence: false,
    ...over,
  }
}

describe('the events of a turn', () => {
  it('shows each tool as a step that runs and then finishes or fails', () => {
    const state = feed(
      ask(),
      't1',
      { type: 'run.started', run_id: 'r' },
      { type: 'tool.requested', call_id: 'c1', tool: 'get_visible_bars' },
      { type: 'tool.requested', call_id: 'c2', tool: 'get_fundamentals' },
      { type: 'tool.completed', call_id: 'c1', tool: 'get_visible_bars', ok: true, reason: null },
      {
        type: 'tool.completed',
        call_id: 'c2',
        tool: 'get_fundamentals',
        ok: false,
        reason: 'TIMEOUT',
      },
    )
    expect(state.turns[0]?.steps).toEqual([
      { callId: 'c1', tool: 'get_visible_bars', state: 'done' },
      { callId: 'c2', tool: 'get_fundamentals', state: 'failed' },
    ])
  })

  it('does not add a step twice for the same call', () => {
    const request: AiEvent = { type: 'tool.requested', call_id: 'c1', tool: 'get_visible_bars' }
    expect(feed(ask(), 't1', request, request).turns[0]?.steps).toHaveLength(1)
  })

  it('ignores the end of a call it never saw begin', () => {
    const state = feed(ask(), 't1', {
      type: 'tool.completed',
      call_id: 'ghost',
      tool: 'x',
      ok: true,
      reason: null,
    })
    expect(state.turns[0]?.steps).toEqual([])
  })

  it('adds streamed text as it comes', () => {
    const state = feed(
      ask(),
      't1',
      { type: 'message.delta', text: 'It ' },
      { type: 'message.delta', text: 'rose.' },
    )
    expect(state.turns[0]?.answer).toBe('It rose.')
  })

  it('replaces streamed text with the completed answer, its citations and its flag', () => {
    const state = feed(
      ask(),
      't1',
      { type: 'message.delta', text: 'draft' },
      { type: 'citation.added', citation: CITATION },
      completed('Final [E1]', { citations: [CITATION], insufficient_evidence: true }),
    )
    const turn = state.turns[0]
    expect(turn).toMatchObject({
      status: 'completed',
      answer: 'Final [E1]',
      citations: [CITATION],
      insufficientEvidence: true,
    })
    expect(isRunning(state)).toBe(false)
  })

  it('keeps a citation only once', () => {
    const add: AiEvent = { type: 'citation.added', citation: CITATION }
    expect(feed(ask(), 't1', add, add).turns[0]?.citations).toEqual([CITATION])
  })

  it('collects warnings in order', () => {
    const state = feed(
      ask(),
      't1',
      { type: 'warning', code: 'A', message: 'first' },
      { type: 'warning', code: 'B', message: 'second' },
    )
    expect(state.turns[0]?.warnings).toEqual([
      { code: 'A', message: 'first' },
      { code: 'B', message: 'second' },
    ])
  })

  it('records a failure the server names', () => {
    const state = feed(ask(), 't1', {
      type: 'run.failed',
      code: 'AI_NOT_CONFIGURED',
      message: 'The assistant is not connected to a model.',
    })
    expect(state.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'AI_NOT_CONFIGURED', message: 'The assistant is not connected to a model.' },
    })
    expect(isRunning(state)).toBe(false)
  })

  it('takes no more events once the turn has ended', () => {
    const done = feed(ask(), 't1', completed('Done.'))
    const after = feed(done, 't1', { type: 'message.delta', text: ' more' })
    expect(after.turns[0]?.answer).toBe('Done.')
    const failed = feed(ask(), 't1', { type: 'run.failed', code: 'X', message: 'm' })
    expect(feed(failed, 't1', completed('late')).turns[0]?.status).toBe('failed')
  })

  it('changes only the turn the event is for', () => {
    const two = ask(ask(), 't2', 'Second?')
    const state = feed(two, 't2', { type: 'message.delta', text: 'x' })
    expect(state.turns.map((t) => t.answer)).toEqual(['', 'x'])
  })
})

describe('stopping and failing from the page', () => {
  it('marks a running turn stopped and leaves what it had', () => {
    const state = reduce(feed(ask(), 't1', { type: 'message.delta', text: 'partial' }), {
      type: 'stopped',
      id: 't1',
    })
    expect(state.turns[0]).toMatchObject({ status: 'stopped', answer: 'partial' })
    expect(isRunning(state)).toBe(false)
  })

  it('does not stop a turn that has already ended', () => {
    const done = feed(ask(), 't1', completed('Done.'))
    expect(reduce(done, { type: 'stopped', id: 't1' }).turns[0]?.status).toBe('completed')
  })

  it('records a failure the page itself met', () => {
    const state = reduce(ask(), {
      type: 'failed',
      id: 't1',
      code: 'NETWORK',
      message: 'No network.',
    })
    expect(state.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'NETWORK', message: 'No network.' },
    })
  })

  it('does not overwrite an ended turn with a page failure', () => {
    const done = feed(ask(), 't1', completed('Done.'))
    expect(
      reduce(done, { type: 'failed', id: 't1', code: 'X', message: 'm' }).turns[0]?.status,
    ).toBe('completed')
  })

  it('clears the conversation', () => {
    expect(reduce(ask(), { type: 'clear' })).toEqual(INITIAL)
  })
})

describe('what a step says', () => {
  const step = (tool: string, state: ToolStep['state']): ToolStep => ({ callId: 'c', tool, state })

  it.each([
    ['get_visible_bars', 'Reading price bars…', 'Read price bars', 'Could not read price bars'],
    ['get_news_events', 'Loading verified news…', 'Loaded verified news', 'Could not load news'],
    ['get_filing_list', 'Checking filings…', 'Checked filings', 'Could not check filings'],
    [
      'get_fundamentals',
      'Reading company figures…',
      'Read company figures',
      'Could not read company figures',
    ],
  ])('has a sentence for %s in each state', (tool, running, done, failed) => {
    expect(stepLabel(step(tool, 'running'))).toBe(running)
    expect(stepLabel(step(tool, 'done'))).toBe(done)
    expect(stepLabel(step(tool, 'failed'))).toBe(failed)
  })

  it('has a sentence for every tool the server offers', () => {
    const tools = [
      'get_active_workspace',
      'get_chart_snapshot',
      'get_visible_bars',
      'get_indicator_values',
      'get_drawing_objects',
      'get_instrument_profile',
      'get_fundamentals',
      'get_filing_list',
      'get_news_events',
      'get_event_sources',
      'get_scheduled_events',
    ]
    for (const tool of tools) {
      for (const state of ['running', 'done', 'failed'] as const) {
        expect(stepLabel(step(tool, state))).not.toMatch(
          /Checking data|Checked data|Could not check data/,
        )
      }
    }
  })

  it('says something plain for a tool it does not know and never shows the tool name', () => {
    expect(stepLabel(step('get_secret_thing', 'running'))).toBe('Checking data…')
    expect(stepLabel(step('get_secret_thing', 'done'))).toBe('Checked data')
    expect(stepLabel(step('get_secret_thing', 'failed'))).toBe('Could not check data')
  })
})

describe('a run the user stopped (M10.52)', () => {
  it('is a stop, not a failure, when the server ends it with the cancelled code', () => {
    const state = feed(ask(INITIAL, 't1'), 't1', {
      type: 'message.delta',
      text: 'Part',
    })
    const after = reduce(state, {
      type: 'event',
      id: 't1',
      event: { type: 'run.failed', code: 'AI_RUN_CANCELLED', message: 'The run was stopped.' },
    })
    expect(after.turns[0]).toMatchObject({ status: 'stopped', answer: 'Part', failure: null })
    expect(isRunning(after)).toBe(false)
  })

  it('leaves every other failure a failure', () => {
    const after = feed(ask(INITIAL, 't1'), 't1', {
      type: 'run.failed',
      code: 'AI_ASSISTANT_DEGRADED',
      message: 'Down.',
    })
    expect(after.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'AI_ASSISTANT_DEGRADED', message: 'Down.' },
    })
  })
})

describe('loading a stored conversation', () => {
  const stored = {
    id: 'stored-1',
    question: 'Earlier?',
    status: 'completed' as const,
    steps: [],
    warnings: [],
    answer: 'Earlier answer.',
    citations: [],
    insufficientEvidence: false,
    failure: null,
  }

  it('replaces what was on screen with the stored turns', () => {
    const before = feed(ask(INITIAL, 't1', 'Live?'), 't1', {
      type: 'message.delta',
      text: 'partial',
    })
    const after = reduce(before, { type: 'load', turns: [stored] })
    expect(after.turns).toEqual([stored])
    expect(isRunning(after)).toBe(false)
  })

  it('can be asked to show nothing', () => {
    expect(reduce(ask(), { type: 'load', turns: [] })).toEqual(INITIAL)
  })

  it('drops a turn that turned out to be nothing, and only that one', () => {
    const state = reduce(reduce(INITIAL, { type: 'load', turns: [stored] }), {
      type: 'ask',
      id: 't2',
      question: 'Resumed?',
    })
    expect(state.turns.map((turn) => turn.id)).toEqual(['stored-1', 't2'])
    const after = reduce(state, { type: 'discard', id: 't2' })
    expect(after.turns).toEqual([stored])
    expect(isRunning(after)).toBe(false)
    expect(reduce(after, { type: 'discard', id: 'unknown' }).turns).toEqual([stored])
  })

  it('leaves later events for a turn that is no longer shown with nothing to change', () => {
    const loaded = reduce(ask(), { type: 'load', turns: [stored] })
    const after = reduce(loaded, {
      type: 'event',
      id: 't1',
      event: { type: 'message.delta', text: 'late' },
    })
    expect(after.turns).toEqual([stored])
  })
})
