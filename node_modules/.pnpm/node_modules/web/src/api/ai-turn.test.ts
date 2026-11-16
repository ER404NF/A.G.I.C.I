import { describe, expect, it } from 'vitest'
import { fetchMock } from '../test/setup'
import { AiStreamError, type AiEvent } from './ai-events'
import { cancelRun, streamRun, streamTurn } from './ai-turn'
import { ApiRequestError } from './client'

const encoder = new TextEncoder()

function frame(event: unknown): string {
  const type = (event as { type: string }).type
  return `event: ${type}\ndata: ${JSON.stringify(event)}\n\n`
}

function streamOf(chunks: Uint8Array[], onCancel?: () => void): ReadableStream<Uint8Array> {
  let next = 0
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      const chunk = chunks[next++]
      if (chunk) controller.enqueue(chunk)
      else controller.close()
    },
    cancel() {
      onCancel?.()
    },
  })
}

function reply(chunks: Uint8Array[], onCancel?: () => void): Response {
  return new Response(streamOf(chunks, onCancel), {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

function bytes(text: string): Uint8Array {
  return encoder.encode(text)
}

async function collect(
  body: Parameters<typeof streamTurn>[0],
  signal = new AbortController().signal,
) {
  const events: AiEvent[] = []
  for await (const event of streamTurn(body, signal)) events.push(event)
  return events
}

const RUN = frame({ type: 'run.started', run_id: 'r1' })
const DELTA = frame({ type: 'message.delta', text: 'Hello' })
const DONE = frame({
  type: 'message.completed',
  content: 'Hello',
  finish_reason: 'stop',
  citations: [],
  insufficient_evidence: false,
})

describe('streamTurn', () => {
  it('posts the question to the turn endpoint with the session and the request id', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes(RUN + DONE)]))
    await collect({ question: 'How is it doing?' })
    const request = fetchMock.mock.calls[0]?.[0] as Request
    expect(request.method).toBe('POST')
    expect(new URL(request.url).pathname).toBe('/api/v1/ai/turn')
    expect(await request.clone().json()).toEqual({ question: 'How is it doing?' })
    expect(request.credentials).toBe('include')
    expect(request.headers.get('X-Request-ID')).toBeTruthy()
  })

  it('sends the chart the page claims and the replay time, and nothing else', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes(DONE)]))
    const body = {
      question: 'Explain this.',
      as_of: '2026-03-31T20:00:00Z',
      chart: {
        instrument_id: '00000000-0000-0000-0000-000000000001',
        timeframe_seconds: 900,
        visible_from: '2026-03-01T00:00:00Z',
        visible_to: '2026-03-31T00:00:00Z',
        session_mode: 'REGULAR_ONLY' as const,
        scale_mode: 'PRICE' as const,
      },
    }
    await collect(body)
    const request = fetchMock.mock.calls[0]?.[0] as Request
    expect(await request.clone().json()).toEqual(body)
  })

  it('yields the events in order', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes(RUN + DELTA + DONE)]))
    const events = await collect({ question: 'q' })
    expect(events.map((e) => e.type)).toEqual(['run.started', 'message.delta', 'message.completed'])
  })

  it('reassembles frames split across chunks, even in the middle of a character', async () => {
    const accented = frame({ type: 'message.delta', text: 'café — ok' })
    const all = bytes(RUN + accented + DONE)
    const cut = RUN.length + accented.indexOf('é') + 1 // inside the two bytes of the e-acute
    fetchMock.mockResolvedValueOnce(reply([all.slice(0, 7), all.slice(7, cut), all.slice(cut)]))
    const events = await collect({ question: 'q' })
    expect(events[1]).toEqual({ type: 'message.delta', text: 'café — ok' })
    expect(events).toHaveLength(3)
  })

  it('reads a last frame the server did not finish with a blank line', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes(RUN + DELTA.trimEnd())]))
    const events = await collect({ question: 'q' })
    expect(events.map((e) => e.type)).toEqual(['run.started', 'message.delta'])
  })

  it('refuses a frame it cannot read', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes(RUN + 'data: not json\n\n')]))
    await expect(collect({ question: 'q' })).rejects.toBeInstanceOf(AiStreamError)
  })

  it('turns a refusal before the stream into the normal API error', async () => {
    const envelope = {
      error: { code: 'RESOURCE_NOT_FOUND', message: 'Instrument not found.', request_id: 'req-1' },
    }
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(envelope), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    const failure = await collect({ question: 'q' }).catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(ApiRequestError)
    expect((failure as ApiRequestError).shape).toMatchObject({
      code: 'RESOURCE_NOT_FOUND',
      message: 'Instrument not found.',
    })
  })

  it('refuses a reply that has no body to read', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 200 }))
    await expect(collect({ question: 'q' })).rejects.toBeInstanceOf(ApiRequestError)
  })

  it('carries the wait of a rate limit', async () => {
    const envelope = {
      error: { code: 'RATE_LIMITED', message: 'Slow down.', details: { retry_after_seconds: 12 } },
    }
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(envelope), {
        status: 429,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    const failure = (await collect({ question: 'q' }).catch((e: unknown) => e)) as ApiRequestError
    expect(failure.shape.code).toBe('RATE_LIMITED')
    expect(failure.shape.details).toEqual({ retry_after_seconds: 12 })
  })

  it('closes the stream when the reader stops early', async () => {
    let cancelled = false
    fetchMock.mockResolvedValueOnce(
      reply([bytes(RUN), bytes(DELTA), bytes(DONE)], () => {
        cancelled = true
      }),
    )
    for await (const event of streamTurn({ question: 'q' }, new AbortController().signal)) {
      expect(event.type).toBe('run.started')
      break
    }
    expect(cancelled).toBe(true)
  })

  it('hands the abort signal to the request', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes(DONE)]))
    const controller = new AbortController()
    await collect({ question: 'q' }, controller.signal)
    const request = fetchMock.mock.calls[0]?.[0] as Request
    controller.abort()
    expect(request.signal.aborted).toBe(true)
  })
})

describe('streamRun (M10.101)', () => {
  const NUMBERED = (n: number, text: string) =>
    `id: ${n}\nevent: message.delta\ndata: ${JSON.stringify({ type: 'message.delta', text, sequence: n })}\n\n`

  it('asks for the events after a sequence and reads them', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes(NUMBERED(3, 'c') + NUMBERED(4, 'd'))]))
    const events: AiEvent[] = []
    for await (const event of streamRun('run-9', 2, new AbortController().signal))
      events.push(event)
    const request = fetchMock.mock.calls[0]?.[0] as Request
    expect(request.method).toBe('GET')
    const url = new URL(request.url)
    expect(url.pathname).toBe('/api/v1/ai/runs/run-9/events')
    expect(url.searchParams.get('after')).toBe('2')
    expect(events.map((e) => e.sequence)).toEqual([3, 4])
  })

  it('turns a run that is gone into the normal API error', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'Run not found.' } }),
        { status: 404, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    const failure = await (async () => {
      for await (const event of streamRun('gone', 0, new AbortController().signal)) void event
    })().catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(ApiRequestError)
    expect((failure as ApiRequestError).shape.code).toBe('RESOURCE_NOT_FOUND')
  })

  it('refuses a frame it cannot read, as a new turn does', async () => {
    fetchMock.mockResolvedValueOnce(reply([bytes('data: not json\n\n')]))
    const failure = await (async () => {
      for await (const event of streamRun('r', 0, new AbortController().signal)) void event
    })().catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(AiStreamError)
  })

  it('closes the body when the reader stops early', async () => {
    let cancelled = false
    fetchMock.mockResolvedValueOnce(
      reply([bytes(NUMBERED(1, 'a')), bytes(NUMBERED(2, 'b'))], () => {
        cancelled = true
      }),
    )
    for await (const event of streamRun('r', 0, new AbortController().signal)) {
      expect(event.sequence).toBe(1)
      break
    }
    expect(cancelled).toBe(true)
  })

  it('hands the abort signal to the request', async () => {
    fetchMock.mockResolvedValueOnce(reply([]))
    const controller = new AbortController()
    for await (const event of streamRun('r', 0, controller.signal)) void event
    const request = fetchMock.mock.calls[0]?.[0] as Request
    controller.abort()
    expect(request.signal.aborted).toBe(true)
  })

  it('refuses a body that is missing', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 200 }))
    const failure = await (async () => {
      for await (const event of streamRun('r', 0, new AbortController().signal)) void event
    })().catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(ApiRequestError)
  })
})

describe('cancelRun (M10.52)', () => {
  it('posts the stop for that run', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ run_id: 'run-9', state: 'STOPPED' }), {
        status: 202,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    await cancelRun('run-9')
    const request = fetchMock.mock.calls[0]?.[0] as Request
    expect(request.method).toBe('POST')
    expect(new URL(request.url).pathname).toBe('/api/v1/ai/runs/run-9/cancel')
  })

  it('says why when the server refuses', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'Run not found.' } }),
        { status: 404, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    const failure = await cancelRun('gone').catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(ApiRequestError)
    expect((failure as ApiRequestError).shape.message).toBe('Run not found.')
  })
})
