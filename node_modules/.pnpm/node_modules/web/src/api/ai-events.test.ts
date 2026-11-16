import { describe, expect, it } from 'vitest'
import { AiStreamError, parseFrames, toEvent } from './ai-events'

const CITATION = {
  citation_id: 'C1',
  evidence_id: 'E1',
  source_type: 'filing',
  source_object_id: 'filing:1',
  source_url: 'https://example.com/a.htm',
  locator: '0000320193-27-000005',
  title: '10-K filed 2027-02-20',
  publisher: 'SEC',
  published_at: '2027-02-20T21:00:00Z',
  first_observed_at: '2027-02-20T21:00:30Z',
}

function frame(event: unknown): string {
  const type = (event as { type: string }).type
  return `event: ${type}\ndata: ${JSON.stringify(event)}\n\n`
}

describe('toEvent', () => {
  it('reads each event the server sends', () => {
    expect(toEvent({ type: 'run.started', run_id: 'r1' })).toEqual({
      type: 'run.started',
      run_id: 'r1',
    })
    expect(toEvent({ type: 'message.delta', text: 'hi' })).toEqual({
      type: 'message.delta',
      text: 'hi',
    })
    expect(toEvent({ type: 'tool.requested', call_id: 'c', tool: 'get_visible_bars' })).toEqual({
      type: 'tool.requested',
      call_id: 'c',
      tool: 'get_visible_bars',
    })
    expect(
      toEvent({ type: 'tool.completed', call_id: 'c', tool: 't', ok: false, reason: 'TIMEOUT' }),
    ).toEqual({ type: 'tool.completed', call_id: 'c', tool: 't', ok: false, reason: 'TIMEOUT' })
    expect(toEvent({ type: 'warning', code: 'W', message: 'careful' })).toEqual({
      type: 'warning',
      code: 'W',
      message: 'careful',
    })
    expect(toEvent({ type: 'citation.added', citation: CITATION })).toEqual({
      type: 'citation.added',
      citation: CITATION,
    })
    expect(toEvent({ type: 'run.failed', code: 'AI_X', message: 'bad' })).toEqual({
      type: 'run.failed',
      code: 'AI_X',
      message: 'bad',
    })
  })

  it('reads a completed message with and without citations', () => {
    expect(
      toEvent({
        type: 'message.completed',
        content: 'Done [E1]',
        finish_reason: 'stop',
        usage: null,
        citations: [CITATION],
        insufficient_evidence: false,
      }),
    ).toEqual({
      type: 'message.completed',
      content: 'Done [E1]',
      finish_reason: 'stop',
      citations: [CITATION],
      insufficient_evidence: false,
    })
    expect(
      toEvent({ type: 'message.completed', content: 'x', insufficient_evidence: true }),
    ).toEqual({
      type: 'message.completed',
      content: 'x',
      finish_reason: null,
      citations: [],
      insufficient_evidence: true,
    })
  })

  it('treats an unfinished tool result as not ok and missing nullable fields as null', () => {
    expect(toEvent({ type: 'tool.completed', call_id: 'c', tool: 't' })).toMatchObject({
      ok: false,
      reason: null,
    })
    const minimal = { ...CITATION, source_url: undefined, locator: undefined, title: undefined }
    expect(toEvent({ type: 'citation.added', citation: minimal })).toMatchObject({
      citation: { source_url: null, locator: null, title: null },
    })
  })

  it('ignores a type it does not know', () => {
    expect(toEvent({ type: 'something.new', value: 1 })).toBeNull()
  })

  it.each([
    ['a string', 'x'],
    ['null', null],
    ['an array', []],
    ['text where text is expected', { type: 'message.delta', text: 5 }],
    ['a missing field', { type: 'run.started' }],
    ['a citation that is not an object', { type: 'citation.added', citation: 'E1' }],
    [
      'a citation with a bad field',
      { type: 'citation.added', citation: { ...CITATION, title: 3 } },
    ],
    [
      'a completed message with a bad citation',
      { type: 'message.completed', content: 'x', citations: [1] },
    ],
  ])('refuses %s', (_name, raw) => {
    expect(() => toEvent(raw)).toThrow(AiStreamError)
  })
})

describe('the sequence number of an event (M10.100)', () => {
  it('is kept when the server numbers its events', () => {
    expect(toEvent({ type: 'message.delta', text: 'a', run_id: 'r', sequence: 7 })).toEqual({
      type: 'message.delta',
      text: 'a',
      sequence: 7,
    })
    expect(toEvent({ type: 'run.started', run_id: 'r', sequence: 1 })).toEqual({
      type: 'run.started',
      run_id: 'r',
      sequence: 1,
    })
  })

  it('is left out when there is none, so an older server still works', () => {
    expect(toEvent({ type: 'message.delta', text: 'a' })).toEqual({
      type: 'message.delta',
      text: 'a',
    })
  })

  it.each([[0], [-3], [1.5], ['2'], [null], [NaN]])('is not believed when it is %j', (bad) => {
    const event = toEvent({ type: 'message.delta', text: 'a', sequence: bad })
    expect(event).toEqual({ type: 'message.delta', text: 'a' })
    expect(event && 'sequence' in event).toBe(false)
  })

  it('does not make an unknown event type known', () => {
    expect(toEvent({ type: 'something.new', sequence: 3 })).toBeNull()
  })

  it('is read from each frame of a stream, whatever its id line says', () => {
    const { events } = parseFrames(
      'id: 9\nevent: message.delta\ndata: {"type":"message.delta","text":"x","sequence":4}\n\n',
    )
    expect(events).toEqual([{ type: 'message.delta', text: 'x', sequence: 4 }])
  })
})

describe('parseFrames', () => {
  it('reads the complete frames and keeps the unfinished tail', () => {
    const text =
      frame({ type: 'run.started', run_id: 'r1' }) +
      frame({ type: 'message.delta', text: 'a' }) +
      'event: message.delta\ndata: {"type":"message.de'
    const { events, rest } = parseFrames(text)
    expect(events.map((e) => e.type)).toEqual(['run.started', 'message.delta'])
    expect(rest).toBe('event: message.delta\ndata: {"type":"message.de')
  })

  it('finishes a frame that arrives in pieces', () => {
    const whole = frame({ type: 'message.delta', text: 'hello' })
    const first = parseFrames(whole.slice(0, 20))
    expect(first.events).toEqual([])
    const second = parseFrames(first.rest + whole.slice(20))
    expect(second.events).toEqual([{ type: 'message.delta', text: 'hello' }])
    expect(second.rest).toBe('')
  })

  it('accepts Windows line endings and a data line without the space after the colon', () => {
    const crlf = 'event: message.delta\r\ndata:{"type":"message.delta","text":"x"}\r\n\r\n'
    expect(parseFrames(crlf).events).toEqual([{ type: 'message.delta', text: 'x' }])
  })

  it('ignores comments, other fields and frames with no data', () => {
    const text =
      ': keep-alive\n\nevent: ping\n\nid: 7\nretry: 1000\ndata: {"type":"message.delta","text":"y"}\n\n'
    expect(parseFrames(text).events).toEqual([{ type: 'message.delta', text: 'y' }])
  })

  it('joins the lines of a frame whose data is split over several lines', () => {
    const text = 'data: {"type":"message.delta",\ndata: "text":"z"}\n\n'
    expect(parseFrames(text).events).toEqual([{ type: 'message.delta', text: 'z' }])
  })

  it('skips an unknown event type and keeps going', () => {
    const text = frame({ type: 'future.event' }) + frame({ type: 'message.delta', text: 'ok' })
    expect(parseFrames(text).events).toEqual([{ type: 'message.delta', text: 'ok' }])
  })

  it('refuses a frame whose data is not JSON', () => {
    expect(() => parseFrames('data: not json\n\n')).toThrow(AiStreamError)
  })

  it('keeps text that looks like markup or an escape sequence as plain text', () => {
    const text = frame({ type: 'message.delta', text: '</b>\\n"quoted"' })
    expect(parseFrames(text).events).toEqual([{ type: 'message.delta', text: '</b>\\n"quoted"' }])
  })

  it('returns nothing for an empty buffer', () => {
    expect(parseFrames('')).toEqual({ events: [], rest: '' })
  })
})
