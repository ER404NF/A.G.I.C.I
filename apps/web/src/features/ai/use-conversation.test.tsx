import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ApiRequestError } from '../../api/client'
import { fetchMock } from '../../test/setup'
import { describeFailure, useConversation } from './use-conversation'

const encoder = new TextEncoder()

function frame(event: unknown): string {
  const type = (event as { type: string }).type
  return `event: ${type}\ndata: ${JSON.stringify(event)}\n\n`
}

const DONE = (content: string, extra: Record<string, unknown> = {}) =>
  frame({
    type: 'message.completed',
    content,
    finish_reason: 'stop',
    citations: [],
    insufficient_evidence: false,
    ...extra,
  })

// A reply the test feeds by hand, that ends with an error if the request is aborted (as a real
// fetch does).
function controlled() {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
    },
  })
  const requests: Request[] = []
  fetchMock.mockImplementationOnce((request: Request) => {
    requests.push(request)
    request.signal.addEventListener('abort', () =>
      controller.error(new DOMException('aborted', 'AbortError')),
    )
    return Promise.resolve(
      new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
    )
  })
  return {
    requests,
    push: (text: string) => controller.enqueue(encoder.encode(text)),
    end: () => controller.close(),
  }
}

function reply(...frames: string[]) {
  fetchMock.mockResolvedValueOnce(
    new Response(encoder.encode(frames.join('')), {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    }),
  )
}

function refuse(status: number, error: Record<string, unknown>) {
  fetchMock.mockResolvedValueOnce(
    new Response(JSON.stringify({ error }), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  )
}

describe('useConversation', () => {
  it('starts empty and idle', () => {
    const { result } = renderHook(() => useConversation())
    expect(result.current.state.turns).toEqual([])
    expect(result.current.running).toBe(false)
  })

  it('shows the answer and its citations once the turn is done', async () => {
    const citation = {
      citation_id: 'C1',
      evidence_id: 'E1',
      source_type: 'filing',
      source_object_id: 'filing:1',
      source_url: null,
      locator: null,
      title: '10-K',
      publisher: 'SEC',
      published_at: null,
      first_observed_at: null,
    }
    reply(
      frame({ type: 'run.started', run_id: 'r1' }),
      frame({ type: 'message.delta', text: 'Revenue was 95 [E1].' }),
      frame({ type: 'citation.added', citation }),
      DONE('Revenue was 95 [E1].', { citations: [citation] }),
    )
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('What was revenue?'))
    const turn = result.current.state.turns[0]
    expect(turn).toMatchObject({
      question: 'What was revenue?',
      status: 'completed',
      answer: 'Revenue was 95 [E1].',
      citations: [citation],
    })
    expect(result.current.running).toBe(false)
  })

  it('shows tool progress while the turn is still running', async () => {
    const feed = controlled()
    const { result } = renderHook(() => useConversation())
    let sending!: Promise<void>
    act(() => {
      sending = result.current.send('Check the chart')
    })
    feed.push(
      frame({ type: 'run.started', run_id: 'r' }) +
        frame({ type: 'tool.requested', call_id: 'c1', tool: 'get_visible_bars' }),
    )
    await waitFor(() => expect(result.current.state.turns[0]?.steps).toHaveLength(1))
    expect(result.current.running).toBe(true)
    expect(result.current.state.turns[0]?.steps[0]).toMatchObject({ state: 'running' })
    feed.push(
      frame({
        type: 'tool.completed',
        call_id: 'c1',
        tool: 'get_visible_bars',
        ok: true,
        reason: null,
      }) + DONE('Done.'),
    )
    feed.end()
    await act(() => sending)
    expect(result.current.state.turns[0]?.steps[0]).toMatchObject({ state: 'done' })
    expect(result.current.state.turns[0]?.status).toBe('completed')
  })

  it('sends the chart and the replay time it is given', async () => {
    reply(DONE('ok'))
    const { result } = renderHook(() => useConversation())
    const chart = {
      instrument_id: '00000000-0000-0000-0000-000000000001',
      timeframe_seconds: 60,
      visible_from: '2026-01-01T00:00:00Z',
      visible_to: '2026-01-02T00:00:00Z',
      session_mode: 'REGULAR_ONLY' as const,
      scale_mode: 'PRICE' as const,
    }
    await act(() => result.current.send('hi', { chart, as_of: '2026-01-02T00:00:00Z' }))
    const request = fetchMock.mock.calls[0]?.[0] as Request
    expect(await request.clone().json()).toEqual({
      question: 'hi',
      chart,
      as_of: '2026-01-02T00:00:00Z',
    })
  })

  it('stops the turn in flight and keeps what had arrived', async () => {
    const feed = controlled()
    const { result } = renderHook(() => useConversation())
    let sending!: Promise<void>
    act(() => {
      sending = result.current.send('Long question')
    })
    feed.push(frame({ type: 'message.delta', text: 'Partial' }))
    await waitFor(() => expect(result.current.state.turns[0]?.answer).toBe('Partial'))
    act(() => result.current.stop())
    await act(() => sending)
    expect(result.current.state.turns[0]).toMatchObject({ status: 'stopped', answer: 'Partial' })
    expect(result.current.running).toBe(false)
    expect(feed.requests[0]?.signal.aborted).toBe(true)
  })

  it('stops the turn when the page goes away', async () => {
    const feed = controlled()
    const { result, unmount } = renderHook(() => useConversation())
    act(() => {
      void result.current.send('q')
    })
    await waitFor(() => expect(feed.requests).toHaveLength(1))
    unmount()
    expect(feed.requests[0]?.signal.aborted).toBe(true)
  })

  it('clears the conversation and stops what is running', async () => {
    const feed = controlled()
    const { result } = renderHook(() => useConversation())
    act(() => {
      void result.current.send('q')
    })
    await waitFor(() => expect(feed.requests).toHaveLength(1))
    act(() => result.current.clear())
    expect(feed.requests[0]?.signal.aborted).toBe(true)
    await waitFor(() => expect(result.current.state.turns).toEqual([]))
  })

  it('lets Stop reach a newer turn when an older one ends after it started', async () => {
    const older = controlled()
    const newer = controlled()
    const { result } = renderHook(() => useConversation())
    let first!: Promise<void>
    act(() => {
      first = result.current.send('one')
    })
    await waitFor(() => expect(older.requests).toHaveLength(1))
    act(() => {
      void result.current.send('two')
    })
    await waitFor(() => expect(newer.requests).toHaveLength(1))
    older.push(DONE('First.'))
    older.end()
    await act(() => first)
    act(() => result.current.stop())
    expect(newer.requests[0]?.signal.aborted).toBe(true)
    expect(older.requests[0]?.signal.aborted).toBe(false)
  })

  it('asks the page for what the turn needs, and sends it', async () => {
    reply(DONE('ok'))
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('hi', () => Promise.resolve({ conversation_id: 'c-1' })))
    const request = fetchMock.mock.calls[0]?.[0] as Request
    expect(await request.clone().json()).toEqual({ question: 'hi', conversation_id: 'c-1' })
  })

  it('fails the turn, without asking the server, if what it needs cannot be had', async () => {
    const { result } = renderHook(() => useConversation())
    await act(() =>
      result.current.send('hi', () =>
        Promise.reject(
          new ApiRequestError({
            code: 'RATE_LIMITED',
            message: 'x',
            requestId: null,
            details: { retry_after_seconds: 4 },
          }),
        ),
      ),
    )
    expect(fetchMock).not.toHaveBeenCalled()
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'RATE_LIMITED', message: 'Too many requests. Try again in 4 seconds.' },
    })
  })

  it('shows a stored conversation in place of what was there and stops a turn in flight', async () => {
    const feed = controlled()
    const { result } = renderHook(() => useConversation())
    act(() => {
      void result.current.send('running')
    })
    await waitFor(() => expect(feed.requests).toHaveLength(1))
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
    act(() => result.current.load([stored]))
    expect(feed.requests[0]?.signal.aborted).toBe(true)
    await waitFor(() => expect(result.current.running).toBe(false))
    expect(result.current.state.turns).toEqual([stored])
  })

  it('keeps several turns in order', async () => {
    reply(DONE('One.'))
    reply(DONE('Two.'))
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('first'))
    await act(() => result.current.send('second'))
    expect(result.current.state.turns.map((t) => [t.id, t.question, t.answer])).toEqual([
      ['turn-1', 'first', 'One.'],
      ['turn-2', 'second', 'Two.'],
    ])
  })

  it('says what a refusal before the stream was', async () => {
    refuse(404, { code: 'RESOURCE_NOT_FOUND', message: 'Instrument not found.' })
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'RESOURCE_NOT_FOUND', message: 'Instrument not found.' },
    })
  })

  it('says how long to wait when there are too many requests', async () => {
    refuse(429, {
      code: 'RATE_LIMITED',
      message: 'Too many.',
      details: { retry_after_seconds: 12 },
    })
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]?.failure).toEqual({
      code: 'RATE_LIMITED',
      message: 'Too many requests. Try again in 12 seconds.',
    })
  })

  it('keeps a failure the server named inside the stream', async () => {
    reply(
      frame({ type: 'run.started', run_id: 'r' }),
      frame({
        type: 'run.failed',
        code: 'AI_NOT_CONFIGURED',
        message: 'The assistant is not connected to a model.',
      }),
    )
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'AI_NOT_CONFIGURED', message: 'The assistant is not connected to a model.' },
    })
  })

  it('says so when the network is down', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('network down'))
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]?.failure).toEqual({
      code: 'NETWORK',
      message: 'Could not reach the server. Check your connection and try again.',
    })
  })

  it('says so when a frame cannot be read', async () => {
    reply('data: not json\n\n')
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]?.failure).toEqual({
      code: 'AI_STREAM_UNREADABLE',
      message: 'The reply could not be read. Nothing was changed.',
    })
  })

  it('does not call a turn failed because the stream ended after its answer', async () => {
    reply(frame({ type: 'run.started', run_id: 'r' }), DONE('All good.'))
    const { result } = renderHook(() => useConversation())
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]).toMatchObject({ status: 'completed', failure: null })
  })

  it('says the connection was lost when the reply stops and the run cannot be picked up', async () => {
    reply(
      frame({ type: 'run.started', run_id: 'r' }),
      frame({ type: 'message.delta', text: 'Half' }),
    )
    // the run is picked up again, and when it cannot be the turn says the connection was lost
    fetchMock.mockRejectedValue(new TypeError('network down'))
    const { result } = renderHook(() => useConversation({ reconnectDelayMs: 1 }))
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      answer: 'Half',
      failure: { code: 'AI_CONNECTION_LOST' },
    })
  })
})

describe('describeFailure', () => {
  const shape = (code: string, details: unknown) => ({
    code,
    message: 'Server words.',
    requestId: null,
    details,
  })

  it('uses the server message for most failures', () => {
    expect(describeFailure(shape('VALIDATION_ERROR', null))).toBe('Server words.')
  })

  it('turns a rate limit into a wait', () => {
    expect(describeFailure(shape('RATE_LIMITED', { retry_after_seconds: 7 }))).toBe(
      'Too many requests. Try again in 7 seconds.',
    )
    expect(describeFailure(shape('RATE_LIMITED', { retry_after_seconds: 1.2 }))).toBe(
      'Too many requests. Try again in 2 seconds.',
    )
  })

  it.each([[null], [{}], [{ retry_after_seconds: 'soon' }], [{ retry_after_seconds: 0 }], ['x']])(
    'does not invent a wait for %j',
    (details) => {
      expect(describeFailure(shape('RATE_LIMITED', details))).toBe(
        'Too many requests. Try again shortly.',
      )
    },
  )
})
