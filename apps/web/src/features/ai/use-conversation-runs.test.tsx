import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { fetchMock } from '../../test/setup'
import { MAX_RECONNECTS, RECONNECT_DELAY_MS, useConversation } from './use-conversation'

// M10.101: a run belongs to the server. If the connection drops the page picks the SAME run up again
// from the last event it saw; nothing is shown twice; Stop stops the run on the server.

const encoder = new TextEncoder()
const FAST = { reconnectDelayMs: 1 }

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
  return { requests, answer, push: (text: string) => controller.enqueue(encoder.encode(text)) }
}

// a request starts a moment after the call that makes it, so give it that moment before saying
// that none was made
const settle = () => new Promise((resolve) => setTimeout(resolve, 30))

const calls = () => fetchMock.mock.calls.map((c) => c[0] as Request)
const urls = () =>
  calls().map((r) => `${r.method} ${new URL(r.url).pathname}${new URL(r.url).search}`)

describe('picking a run up again', () => {
  it('reads the rest of the same run from the last event it saw', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), delta(2, 'Hel'))) // cut here
    fetchMock.mockResolvedValueOnce(stream(delta(3, 'lo'), done(4, 'Hello')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls()).toEqual(['POST /api/v1/ai/turn', 'GET /api/v1/ai/runs/run-1/events?after=2'])
    expect(result.current.state.turns[0]).toMatchObject({ status: 'completed', answer: 'Hello' })
  })

  it('never starts a second run to do it', async () => {
    fetchMock.mockResolvedValueOnce(stream(started()))
    fetchMock.mockResolvedValueOnce(stream(done(2, 'Fine.')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls().filter((u) => u.startsWith('POST /api/v1/ai/turn'))).toHaveLength(1)
  })

  it('ignores an event it has already handled', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), delta(2, 'one '), delta(3, 'two ')))
    // the server repeats what was already shown (events 2 and 3) before the new one
    fetchMock.mockResolvedValueOnce(stream(delta(2, 'one '), delta(3, 'two '), delta(4, 'three')))
    fetchMock.mockResolvedValueOnce(stream(done(5, 'one two three')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    // the third read picked up after the fourth event; the answer is the completed message
    expect(urls()[2]).toBe('GET /api/v1/ai/runs/run-1/events?after=4')
    const turn = result.current.state.turns[0]
    expect(turn?.answer).toBe('one two three')
    expect(turn?.status).toBe('completed')
  })

  it('shows streamed text only once when the server repeats it', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), delta(2, 'Half ')))
    fetchMock.mockResolvedValueOnce(stream(delta(2, 'Half '), delta(3, 'whole'))) // repeats event 2
    fetchMock.mockRejectedValue(new TypeError('network down')) // and the run is never finished
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]?.answer).toBe('Half whole') // not "Half Half whole"
  })

  it('tries again when a read of the run fails to connect, and gets there', async () => {
    fetchMock.mockResolvedValueOnce(stream(started()))
    fetchMock.mockRejectedValueOnce(new TypeError('network down'))
    fetchMock.mockRejectedValueOnce(new TypeError('network down'))
    fetchMock.mockResolvedValueOnce(stream(done(2, 'Back.')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls()).toHaveLength(4)
    expect(result.current.state.turns[0]).toMatchObject({ status: 'completed', answer: 'Back.' })
  })

  it('gives up after a bounded number of tries and says the connection was lost', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), delta(2, 'Partial')))
    fetchMock.mockRejectedValue(new TypeError('network down'))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls()).toHaveLength(1 + MAX_RECONNECTS) // the turn, then the tries it is allowed
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      answer: 'Partial', // what had arrived is kept
      failure: { code: 'AI_CONNECTION_LOST' },
    })
    expect(result.current.running).toBe(false)
  })

  it('counts only tries in a row: progress between drops starts the count again', async () => {
    const drops = MAX_RECONNECTS + 2
    fetchMock.mockResolvedValueOnce(stream(started()))
    for (let n = 2; n < 2 + drops; n += 1) fetchMock.mockResolvedValueOnce(stream(delta(n, '.')))
    fetchMock.mockResolvedValueOnce(stream(done(2 + drops, 'Persistent')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]).toMatchObject({ status: 'completed' })
  })

  it('says so at once when the server no longer has the run', async () => {
    fetchMock.mockResolvedValueOnce(stream(started()))
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'Run not found.' } }),
        {
          status: 404,
          headers: { 'Content-Type': 'application/json' },
        },
      ),
    )
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls()).toHaveLength(2) // one try, no more
    expect(result.current.state.turns[0]).toMatchObject({
      status: 'failed',
      failure: { code: 'AI_CONNECTION_LOST' },
    })
  })

  it('does not try to pick up a run it never heard of', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('network down')) // before any event
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls()).toHaveLength(1)
    expect(result.current.state.turns[0]?.failure?.code).toBe('NETWORK')
  })

  it('does not retry a reply it cannot read', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), 'data: not json\n\n'))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls()).toHaveLength(1)
    expect(result.current.state.turns[0]?.failure?.code).toBe('AI_STREAM_UNREADABLE')
  })

  it('waits longer after each failed try', () => {
    expect(RECONNECT_DELAY_MS).toBe(400)
    expect(MAX_RECONNECTS).toBe(5)
  })

  it('does not reconnect once the answer has arrived, even if the stream then breaks', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), done(2, 'Whole answer.')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(urls()).toHaveLength(1)
    expect(result.current.state.turns[0]).toMatchObject({ status: 'completed' })
  })
})

describe('stopping a run', () => {
  it('tells the server to stop it and stops reading', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 202 })) // the cancel
    const { result } = renderHook(() => useConversation(FAST))
    let sending!: Promise<void>
    act(() => {
      sending = result.current.send('Long one')
    })
    feed.push(started())
    await waitFor(() => expect(result.current.running).toBe(true))
    feed.push(delta(2, 'Part'))
    await waitFor(() => expect(result.current.state.turns[0]?.answer).toBe('Part'))
    act(() => result.current.stop())
    await act(() => sending)
    expect(urls()).toEqual(['POST /api/v1/ai/turn', 'POST /api/v1/ai/runs/run-1/cancel'])
    expect(result.current.state.turns[0]).toMatchObject({ status: 'stopped', answer: 'Part' })
    expect(feed.requests[0]?.signal.aborted).toBe(true)
  })

  it('does not ask the server to stop a run it has not heard of yet', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    const { result } = renderHook(() => useConversation(FAST))
    let sending!: Promise<void>
    act(() => {
      sending = result.current.send('q')
    })
    await waitFor(() => expect(feed.requests).toHaveLength(1))
    act(() => result.current.stop())
    await act(() => sending)
    await settle()
    expect(urls()).toEqual(['POST /api/v1/ai/turn']) // nothing to cancel yet
    expect(result.current.state.turns[0]?.status).toBe('stopped')
  })

  it('does not ask the server to stop a turn that has already ended', async () => {
    fetchMock.mockResolvedValueOnce(stream(started(), done(2, 'Done.')))
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    act(() => result.current.stop())
    act(() => result.current.clear())
    await settle()
    expect(urls()).toEqual(['POST /api/v1/ai/turn'])
  })

  it('stops the run when the conversation is cleared or another one is opened', async () => {
    for (const leave of ['clear', 'load'] as const) {
      fetchMock.mockReset()
      const feed = held()
      fetchMock.mockImplementationOnce(feed.answer)
      fetchMock.mockResolvedValueOnce(new Response(null, { status: 202 }))
      const { result, unmount } = renderHook(() => useConversation(FAST))
      let sending!: Promise<void>
      act(() => {
        sending = result.current.send('q')
      })
      feed.push(started())
      await waitFor(() => expect(result.current.running).toBe(true))
      feed.push(delta(2, 'x'))
      await waitFor(() => expect(result.current.state.turns[0]?.answer).toBe('x'))
      act(() => (leave === 'clear' ? result.current.clear() : result.current.load([])))
      await act(() => sending)
      expect(urls()).toEqual(['POST /api/v1/ai/turn', 'POST /api/v1/ai/runs/run-1/cancel'])
      expect(result.current.state.turns).toEqual([])
      unmount()
    }
  })

  it('leaves the run going when the page is left: only the reading stops', async () => {
    const feed = held()
    fetchMock.mockImplementationOnce(feed.answer)
    const { result, unmount } = renderHook(() => useConversation(FAST))
    act(() => {
      void result.current.send('q')
    })
    feed.push(started())
    await waitFor(() => expect(result.current.running).toBe(true))
    unmount()
    expect(feed.requests[0]?.signal.aborted).toBe(true)
    await settle()
    expect(urls()).toEqual(['POST /api/v1/ai/turn']) // no cancel: the answer will still be kept
  })

  it('stops waiting to reconnect when the turn is stopped meanwhile', async () => {
    fetchMock.mockResolvedValueOnce(stream(started())) // cut
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 202 })) // the cancel
    const { result } = renderHook(() => useConversation({ reconnectDelayMs: 10_000 }))
    let sending!: Promise<void>
    act(() => {
      sending = result.current.send('q')
    })
    await waitFor(() => expect(urls()).toHaveLength(1))
    await new Promise((resolve) => setTimeout(resolve, 20)) // now waiting out the delay
    act(() => result.current.stop())
    await act(() => sending)
    expect(result.current.state.turns[0]?.status).toBe('stopped')
    expect(urls()).toEqual(['POST /api/v1/ai/turn', 'POST /api/v1/ai/runs/run-1/cancel'])
  })

  it('shows a stop the server reported as a stop, not as a failure', async () => {
    fetchMock.mockResolvedValueOnce(
      stream(
        started(),
        numbered(2, {
          type: 'run.failed',
          code: 'AI_RUN_CANCELLED',
          message: 'The run was stopped.',
        }),
      ),
    )
    const { result } = renderHook(() => useConversation(FAST))
    await act(() => result.current.send('q'))
    expect(result.current.state.turns[0]).toMatchObject({ status: 'stopped', failure: null })
  })
})
