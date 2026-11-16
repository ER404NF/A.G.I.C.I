import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { fetchMock } from '../../test/setup'
import { type ActiveRun, getActiveRun, setActiveRun } from './active-run'
import { MAX_RECONNECTS, useConversation } from './use-conversation'

// M10.101: a run goes on when the panel is closed. The conversation remembers the run it was waiting
// for, so that reopening the panel can read it again from the start instead of showing nothing until
// the answer lands in the stored conversation.

const encoder = new TextEncoder()
const FAST = { reconnectDelayMs: 1 }
const RUN: ActiveRun = { runId: 'run-1', question: 'What moved?', conversationId: 'c1' }

function numbered(sequence: number, event: Record<string, unknown>): string {
  const body = { ...event, run_id: 'run-1', sequence }
  return `id: ${sequence}\nevent: ${String(event.type)}\ndata: ${JSON.stringify(body)}\n\n`
}

const started = (n = 1) => numbered(n, { type: 'run.started' })
const delta = (n: number, text: string) => numbered(n, { type: 'message.delta', text })
const done = (n: number, content: string) =>
  numbered(n, {
    type: 'message.completed',
    content,
    finish_reason: 'stop',
    citations: [],
    insufficient_evidence: false,
  })

function stream(...frames: string[]): Response {
  return new Response(encoder.encode(frames.join('')), {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

function notFound(): Response {
  return new Response(
    JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'Run not found.' } }),
    { status: 404, headers: { 'Content-Type': 'application/json' } },
  )
}

// a reply fed by hand that ends with an error if the request is aborted, like a real fetch
function held() {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
    },
  })
  const requests: Request[] = []
  const answer = (request: Request) => {
    requests.push(request)
    request.signal.addEventListener('abort', () =>
      controller.error(new DOMException('aborted', 'AbortError')),
    )
    return Promise.resolve(
      new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
    )
  }
  return {
    requests,
    answer,
    push: (text: string) => controller.enqueue(encoder.encode(text)),
    end: () => controller.close(),
  }
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 30))
const urls = () =>
  fetchMock.mock.calls.map((c) => {
    const request = c[0] as Request
    return `${request.method} ${new URL(request.url).pathname}${new URL(request.url).search}`
  })

afterEach(() => setActiveRun(null))

describe('remembering the run that is going', () => {
  it('remembers it once it is announced, with the question and the conversation', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    const { result, unmount } = renderHook(() => useConversation(FAST))
    act(() => {
      void result.current.send('What moved?', { conversation_id: 'c1' })
    })
    expect(getActiveRun()).toBeNull() // nothing is known of the run before it is announced
    feed.push(started())
    await waitFor(() => expect(getActiveRun()).toEqual(RUN))
    unmount()
  })

  it('remembers a run for no stored conversation as having none', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    const { result, unmount } = renderHook(() => useConversation(FAST))
    act(() => {
      void result.current.send('q')
    })
    feed.push(started())
    await waitFor(() =>
      expect(getActiveRun()).toEqual({ ...RUN, question: 'q', conversationId: null }),
    )
    unmount()
  })

  it('gets the conversation from a request the turn waits for', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    const { result, unmount } = renderHook(() => useConversation(FAST))
    act(() => {
      void result.current.send('What moved?', () => Promise.resolve({ conversation_id: 'c9' }))
    })
    feed.push(started())
    await waitFor(() => expect(getActiveRun()?.conversationId).toBe('c9'))
    unmount()
  })

  it('keeps it when the page is left: the run goes on and can be picked up', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    const { result, unmount } = renderHook(() => useConversation(FAST))
    act(() => {
      void result.current.send('What moved?', { conversation_id: 'c1' })
    })
    feed.push(started())
    await waitFor(() => expect(getActiveRun()).toEqual(RUN))
    unmount()
    await settle()
    expect(getActiveRun()).toEqual(RUN)
  })

  it('forgets it when the answer arrives', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), done(2, 'Done.')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q', { conversation_id: 'c1' }))
    expect(getActiveRun()).toBeNull()
  })

  it('forgets it when the run fails', async () => {
    fetchMock.mockResolvedValueOnce(
      stream(
        started(),
        numbered(2, { type: 'run.failed', code: 'AI_INTERNAL_ERROR', message: 'It broke.' }),
      ),
    )
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q', { conversation_id: 'c1' }))
    expect(getActiveRun()).toBeNull()
  })

  it('forgets it when the connection could not be picked up again', async () => {
    fetchMock.mockResolvedValueOnce(stream(started()))
    fetchMock.mockResolvedValueOnce(notFound())
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q', { conversation_id: 'c1' }))
    expect(result.current.state.turns[0]?.failure?.code).toBe('AI_CONNECTION_LOST')
    expect(getActiveRun()).toBeNull()
  })

  it('forgets it when the user stops the run', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 202 }))
    const { result } = renderHook(() => useConversation(FAST))
    let sending!: Promise<void>
    act(() => {
      sending = result.current.send('q', { conversation_id: 'c1' })
    })
    feed.push(started())
    await waitFor(() => expect(getActiveRun()).not.toBeNull())
    act(() => result.current.stop())
    await act(() => sending)
    expect(getActiveRun()).toBeNull()
  })

  it('forgets it when the conversation is cleared or another one is opened', async () => {
    for (const leave of ['clear', 'load'] as const) {
      fetchMock.mockReset()
      const feed = held()
      fetchMock.mockImplementationOnce(feed.answer)
      fetchMock.mockResolvedValueOnce(new Response(null, { status: 202 }))
      const { result, unmount } = renderHook(() => useConversation(FAST))
      let sending!: Promise<void>
      act(() => {
        sending = result.current.send('q', { conversation_id: 'c1' })
      })
      feed.push(started())
      await waitFor(() => expect(getActiveRun()).not.toBeNull())
      act(() => (leave === 'clear' ? result.current.clear() : result.current.load([])))
      await act(() => sending)
      expect(getActiveRun()).toBeNull()
      unmount()
    }
  })

  it('does not forget a different run when this one ends', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    const { result } = renderHook(() => useConversation(FAST))
    let sending!: Promise<void>
    act(() => {
      sending = result.current.send('q', { conversation_id: 'c1' })
    })
    feed.push(started())
    await waitFor(() => expect(getActiveRun()).toEqual({ ...RUN, question: 'q' }))
    const other = { runId: 'run-2', question: 'Other', conversationId: 'c2' }
    setActiveRun(other) // a newer run took its place before this one ended
    feed.push(done(2, 'Done.'))
    feed.end()
    await act(() => sending)
    expect(getActiveRun()).toEqual(other)
  })
})

describe('resuming a run', () => {
  it('shows its question and reads it from the start without starting another', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), delta(2, 'Part '), done(3, 'Part two.')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.resume(RUN))
    expect(urls()).toEqual(['GET /api/v1/ai/runs/run-1/events?after=0'])
    expect(result.current.state.turns).toHaveLength(1)
    expect(result.current.state.turns[0]).toMatchObject({
      question: 'What moved?',
      status: 'completed',
      answer: 'Part two.',
    })
    expect(getActiveRun()).toBeNull() // it ended
  })

  it('can be stopped like any turn, which tells the server', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 202 }))
    setActiveRun(RUN)
    const { result } = renderHook(() => useConversation(FAST))
    let resuming!: Promise<void>
    act(() => {
      resuming = result.current.resume(RUN)
    })
    feed.push(delta(2, 'Part'))
    await waitFor(() => expect(result.current.state.turns[0]?.answer).toBe('Part'))
    expect(result.current.running).toBe(true)
    act(() => result.current.stop())
    await act(() => resuming)
    expect(urls()).toEqual([
      'GET /api/v1/ai/runs/run-1/events?after=0',
      'POST /api/v1/ai/runs/run-1/cancel',
    ])
    expect(result.current.state.turns[0]?.status).toBe('stopped')
    expect(getActiveRun()).toBeNull()
  })

  it('keeps reading the same run if the connection drops again', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), delta(2, 'Half ')))
    fetchMock.mockResolvedValueOnce(stream(delta(3, 'and half'), done(4, 'Half and half')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.resume(RUN))
    expect(urls()).toEqual([
      'GET /api/v1/ai/runs/run-1/events?after=0',
      'GET /api/v1/ai/runs/run-1/events?after=2',
    ])
    expect(result.current.state.turns[0]).toMatchObject({ status: 'completed' })
  })

  it('leaves nothing behind when the server no longer has a run it has heard nothing of', async () => {
    setActiveRun(RUN)
    fetchMock.mockResolvedValueOnce(notFound())
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.resume(RUN))
    expect(urls()).toHaveLength(1) // one try, no more
    expect(result.current.state.turns).toEqual([]) // not even the question
    expect(result.current.running).toBe(false)
    expect(getActiveRun()).toBeNull()
  })

  it('says the connection was lost if the run disappears after it was being read', async () => {
    setActiveRun(RUN)
    fetchMock.mockResolvedValueOnce(stream(started(), delta(2, 'Part ')))
    fetchMock.mockResolvedValueOnce(notFound())
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.resume(RUN))
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      answer: 'Part ',
      failure: { code: 'AI_CONNECTION_LOST' },
    })
    expect(getActiveRun()).toBeNull()
  })

  it('keeps what it was reading when it is left again before the end', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    setActiveRun(RUN)
    const { result, unmount } = renderHook(() => useConversation(FAST))
    act(() => {
      void result.current.resume(RUN)
    })
    feed.push(delta(2, 'Part'))
    await waitFor(() => expect(result.current.state.turns[0]?.answer).toBe('Part'))
    unmount()
    await settle()
    expect(getActiveRun()).toEqual(RUN) // still the run to pick up next time
    expect(urls()).toEqual(['GET /api/v1/ai/runs/run-1/events?after=0']) // and nothing cancelled
  })

  it('gives up after a bounded number of tries and forgets the run', async () => {
    setActiveRun(RUN)
    fetchMock.mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ error: { code: 'INTERNAL_ERROR', message: 'It broke.' } }), {
          status: 500,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.resume(RUN))
    expect(urls()).toHaveLength(1 + MAX_RECONNECTS)
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'AI_CONNECTION_LOST' },
    })
    expect(getActiveRun()).toBeNull()
  })
})
