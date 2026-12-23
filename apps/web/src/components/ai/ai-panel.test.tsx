import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setActiveAiConversation } from '../../features/ai/active-conversation'
import { getActiveRun, setActiveRun } from '../../features/ai/active-run'
import { setAiChartContext } from '../../features/ai/chart-context'
import { clearPreferences } from '../../lib/ui-preferences'
import { setFixtureModeForTests } from '../../services/saved.service'
import { fetchMock } from '../../test/setup'
import { mockApi, SIGNED_IN, type ApiCall, type MockResponder } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'
import { DESKTOP, setViewport } from '../../test/viewport'

const NO_NEWS: Record<string, MockResponder> = {
  'GET /api/v1/news': { status: 200, body: { items: [], next_cursor: null, as_of: null } },
  'GET /api/v1/news/sources': { status: 200, body: { sources: [] } },
}
const CAPABILITIES: MockResponder = { status: 200, body: { capabilities: [] } }
const BASE = { ...SIGNED_IN, ...NO_NEWS, 'GET /api/v1/meta/capabilities': CAPABILITIES }
const NEW_CONVERSATION = {
  conversation_id: '00000000-0000-0000-0000-0000000000c1',
  title: 'New conversation',
  scope: 'GLOBAL',
  instrument_id: null,
  as_of: null,
  created_at: '2026-10-31T00:00:00Z',
  updated_at: '2026-10-31T00:00:00Z',
  message_count: 0,
}
const CONNECTED = {
  ...BASE,
  'GET /api/v1/ai/status': { status: 200, body: { configured: true, model: 'fast-model' } },
  'GET /api/v1/ai/conversations': { status: 200, body: { conversations: [] } },
  'POST /api/v1/ai/conversations': { status: 201, body: NEW_CONVERSATION },
}
const encoder = new TextEncoder()

function frame(event: unknown): string {
  const type = (event as { type: string }).type
  return `event: ${type}\ndata: ${JSON.stringify(event)}\n\n`
}

function done(content: string, citations: unknown[] = []) {
  return frame({
    type: 'message.completed',
    content,
    finish_reason: 'stop',
    citations,
    insufficient_evidence: false,
  })
}

function streamResponse(...frames: string[]): Response {
  return new Response(encoder.encode(frames.join('')), {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

// The next POST /ai/turn is answered by `reply`; every other request (the conversation that a first
// question creates, the lists) still goes to the routes `mockApi` was given.
function answerTurn(reply: (request: Request) => Promise<Response>): void {
  const routes = fetchMock.getMockImplementation()
  let pending = true
  fetchMock.mockImplementation((input: Request | string) => {
    const request = typeof input === 'string' ? new Request(input) : input
    const isTurn = request.method === 'POST' && new URL(request.url).pathname === '/api/v1/ai/turn'
    if (pending && isTurn) {
      pending = false
      return reply(request)
    }
    return routes ? routes(input) : Promise.reject(new Error('unmocked request'))
  })
}

function answerTurnWith(response: Response): void {
  answerTurn(() => Promise.resolve(response))
}

const CHART = {
  instrumentId: '00000000-0000-0000-0000-000000000001',
  symbol: 'AAPL',
  timeframeLabel: '15m',
  timeframeSeconds: 900,
  visibleFrom: '2026-03-01T00:00:00.000Z',
  visibleTo: '2026-03-31T00:00:00.000Z',
  sessionMode: 'REGULAR_ONLY' as const,
  scaleMode: 'PRICE' as const,
}

beforeEach(() => {
  clearPreferences()
  setFixtureModeForTests('live')
  setViewport(DESKTOP)
})
afterEach(() => {
  setAiChartContext(null)
  setActiveAiConversation(null)
  setActiveRun(null)
  setFixtureModeForTests('live')
})

async function open() {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Ask the research AI' }))
  // on desktop the panel is docked beside the page, not a dialog over it (M10.48)
  const dialog = await screen.findByRole('complementary', { name: 'AI Research' })
  return { user, dialog }
}

describe('when no model is configured', () => {
  it('says the assistant is not connected and offers nothing to type into', async () => {
    mockApi({
      ...BASE,
      'GET /api/v1/ai/status': { status: 200, body: { configured: false, model: null } },
    })
    renderApp('/app')
    const { dialog } = await open()
    expect(await within(dialog).findByText('AI research is not connected yet.')).toBeTruthy()
    expect(
      within(dialog).getByText(/With your own NVIDIA key you can ask questions about your charts/),
    ).toBeTruthy()
    expect(within(dialog).getByRole('link', { name: 'Open the setup check' })).toBeTruthy()
    expect(within(dialog).queryByRole('textbox')).toBeNull()
  })

  it('does not claim a connection it has not seen when the status cannot be read', async () => {
    mockApi({
      ...BASE,
      'GET /api/v1/ai/status': {
        status: 500,
        body: { error: { code: 'INTERNAL_ERROR', message: 'x' } },
      },
    })
    renderApp('/app')
    const { dialog } = await open()
    expect(await within(dialog).findByText('AI research is not connected yet.')).toBeTruthy()
    expect(within(dialog).queryByRole('textbox')).toBeNull()
  })

  it('says it is checking while the status is still unknown', async () => {
    mockApi({ ...BASE, 'GET /api/v1/ai/status': () => ({ status: 200 }) })
    fetchMock.mockImplementation((input: Request | string) => {
      const request = typeof input === 'string' ? new Request(input) : input
      const path = new URL(request.url).pathname
      if (path === '/api/v1/ai/status') return new Promise<Response>(() => undefined)
      const key = `${request.method} ${path}`
      const hit = (BASE as Record<string, { status: number; body?: unknown }>)[key]
      return Promise.resolve(
        new Response(JSON.stringify(hit?.body ?? {}), {
          status: hit?.status ?? 404,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
    })
    renderApp('/app')
    const { dialog } = await open()
    expect(within(dialog).getByText('Checking whether the assistant is connected…')).toBeTruthy()
    expect(within(dialog).queryByText('AI research is not connected yet.')).toBeNull()
  })
})

describe('when a model is configured', () => {
  it('opens a conversation with a question box, the context and the research disclaimer', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    expect(box).toBeTruthy()
    expect(within(dialog).getByText(/This is research, not financial advice/)).toBeTruthy()
    const context = within(dialog).getByRole('group', { name: 'Context' })
    expect(context.textContent).toContain('No chart open')
    expect(context.textContent).toContain('As-of: Live')
    expect(
      (within(dialog).getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled,
    ).toBe(true)
  })

  it('sends a question, shows the answer with its sources and clears the box', async () => {
    const calls = mockApi(CONNECTED)
    const citation = {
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
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    answerTurn((request: Request) => {
      calls.push({ method: request.method, path: new URL(request.url).pathname, request })
      return Promise.resolve(
        streamResponse(
          frame({ type: 'run.started', run_id: 'r' }),
          frame({ type: 'tool.requested', call_id: 'c1', tool: 'get_filing_list' }),
          frame({
            type: 'tool.completed',
            call_id: 'c1',
            tool: 'get_filing_list',
            ok: true,
            reason: null,
          }),
          done('Revenue rose [E1].', [citation]),
        ),
      )
    })
    await user.type(box, 'What changed?')
    await user.click(within(dialog).getByRole('button', { name: 'Send' }))
    expect(await within(dialog).findByText(/Revenue rose/)).toBeTruthy()
    expect(within(dialog).getByRole('link', { name: 'Source 1' })).toBeTruthy()
    expect(within(dialog).getByText('Checked filings')).toBeTruthy()
    expect(
      within(dialog)
        .getByRole('link', { name: /Open the source/ })
        .getAttribute('href'),
    ).toBe('https://www.sec.gov/x.htm')
    expect((box as HTMLTextAreaElement).value).toBe('')
    const turn = calls.find((c) => c.path === '/api/v1/ai/turn')
    expect(turn?.method).toBe('POST')
    expect(await turn?.request.clone().json()).toEqual({
      question: 'What changed?',
      conversation_id: NEW_CONVERSATION.conversation_id,
    })
  })

  it('sends on Enter and keeps a new line for Shift+Enter', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = (await within(dialog).findByRole('textbox', {
      name: 'Ask the research AI',
    })) as HTMLTextAreaElement
    answerTurnWith(streamResponse(done('Fine.')))
    await user.type(box, 'line one{Shift>}{Enter}{/Shift}line two')
    expect(box.value).toBe('line one\nline two')
    await user.keyboard('{Enter}')
    expect(await within(dialog).findByText('Fine.')).toBeTruthy()
    expect(box.value).toBe('')
  })

  it('does not send a question of only spaces', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    await user.type(box, '   ')
    expect(
      (within(dialog).getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled,
    ).toBe(true)
    await user.keyboard('{Enter}')
    expect(within(dialog).getByText(/Ask about the chart you have open/)).toBeTruthy() // no turn was added
    expect(
      fetchMock.mock.calls.some(
        (c) => new URL((c[0] as Request).url).pathname === '/api/v1/ai/turn',
      ),
    ).toBe(false)
  })

  it('offers Stop while a turn runs, and keeps what had arrived', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    let controller!: ReadableStreamDefaultController<Uint8Array>
    answerTurn((request: Request) => {
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          controller = c
        },
      })
      request.signal.addEventListener('abort', () =>
        controller.error(new DOMException('aborted', 'AbortError')),
      )
      return Promise.resolve(
        new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
      )
    })
    await user.type(box, 'Long one')
    await user.click(within(dialog).getByRole('button', { name: 'Send' }))
    const stop = await within(dialog).findByRole('button', { name: 'Stop' })
    controller.enqueue(encoder.encode(frame({ type: 'message.delta', text: 'Partial answer' })))
    expect(await within(dialog).findByText('Partial answer')).toBeTruthy()
    await user.click(stop)
    expect(await within(dialog).findByText('Stopped.')).toBeTruthy()
    expect(within(dialog).queryByRole('button', { name: 'Stop' })).toBeNull()
    expect(within(dialog).getByText('Partial answer')).toBeTruthy()
  })

  it('tells the server to stop the run, which it owns, when Stop is pressed', async () => {
    const calls = mockApi({
      ...CONNECTED,
      'POST /api/v1/ai/runs/run-7/cancel': {
        status: 202,
        body: { run_id: 'run-7', state: 'STOPPED' },
      },
    })
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    let controller!: ReadableStreamDefaultController<Uint8Array>
    answerTurn((request: Request) => {
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          controller = c
        },
      })
      request.signal.addEventListener('abort', () =>
        controller.error(new DOMException('aborted', 'AbortError')),
      )
      return Promise.resolve(
        new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
      )
    })
    await user.type(box, 'Long one')
    await user.click(within(dialog).getByRole('button', { name: 'Send' }))
    const stop = await within(dialog).findByRole('button', { name: 'Stop' })
    controller.enqueue(encoder.encode(frame({ type: 'run.started', run_id: 'run-7' })))
    controller.enqueue(encoder.encode(frame({ type: 'message.delta', text: 'Working on it' })))
    expect(await within(dialog).findByText('Working on it')).toBeTruthy()
    await user.click(stop)
    expect(await within(dialog).findByText('Stopped.')).toBeTruthy()
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'POST' && c.path === '/api/v1/ai/runs/run-7/cancel'),
      ).toBe(true),
    )
  })

  it('shows the answer of a run whose connection dropped once it has been picked up again', async () => {
    mockApi({
      ...CONNECTED,
      'GET /api/v1/ai/runs/run-8/events': () => ({ status: 200 }),
    })
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    answerTurnWith(streamResponse(frame({ type: 'run.started', run_id: 'run-8' }))) // cut here
    // the next request for the run's events (after the cut) is answered with the rest
    const routes = fetchMock.getMockImplementation()
    fetchMock.mockImplementation((input: Request | string) => {
      const request = typeof input === 'string' ? new Request(input) : input
      if (
        request.method === 'GET' &&
        new URL(request.url).pathname === '/api/v1/ai/runs/run-8/events'
      ) {
        return Promise.resolve(streamResponse(done('The rest of the answer.')))
      }
      return routes ? routes(input) : Promise.reject(new Error('unmocked'))
    })
    await user.type(box, 'Question{Enter}')
    expect(await within(dialog).findByText('The rest of the answer.')).toBeTruthy()
    expect(within(dialog).queryByRole('alert')).toBeNull() // no failure was ever shown
  })

  it('shows a refusal before the stream as an alert and lets the user try again', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    answerTurnWith(
      new Response(
        JSON.stringify({
          error: { code: 'RATE_LIMITED', message: 'x', details: { retry_after_seconds: 9 } },
        }),
        { status: 429, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    await user.type(box, 'q')
    await user.click(within(dialog).getByRole('button', { name: 'Send' }))
    expect((await within(dialog).findByRole('alert')).textContent).toBe(
      'Too many requests. Try again in 9 seconds.',
    )
    expect(within(dialog).queryByRole('button', { name: 'Stop' })).toBeNull()
    await user.type(box, 'again')
    expect(
      (within(dialog).getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled,
    ).toBe(false)
  })

  it('clears the conversation', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    answerTurnWith(streamResponse(done('An answer.')))
    await user.type(box, 'q{Enter}')
    expect(await within(dialog).findByText('An answer.')).toBeTruthy()
    const clear = within(dialog).getByRole('button', { name: 'Clear conversation' })
    expect((clear as HTMLButtonElement).disabled).toBe(false)
    await user.click(clear)
    expect(within(dialog).queryByText('An answer.')).toBeNull()
    expect(
      (within(dialog).getByRole('button', { name: 'Clear conversation' }) as HTMLButtonElement)
        .disabled,
    ).toBe(true)
  })
})

describe('the chart the panel was opened over', () => {
  it('names the chart and sends it as the claim', async () => {
    const calls = mockApi(CONNECTED)
    setAiChartContext(CHART)
    renderApp('/app')
    const { user, dialog } = await open()
    const context = await within(dialog).findByRole('group', { name: 'Context' })
    expect(context.textContent).toContain('AAPL')
    expect(context.textContent).toContain('15m')
    expect(context.textContent).toContain('Visible chart')
    answerTurn((request: Request) => {
      calls.push({ method: request.method, path: new URL(request.url).pathname, request })
      return Promise.resolve(streamResponse(done('It is up.')))
    })
    const box = within(dialog).getByRole('textbox', { name: 'Ask the research AI' })
    await user.type(box, 'Explain this chart{Enter}')
    await within(dialog).findByText('It is up.')
    const turn = calls.find((c) => c.path === '/api/v1/ai/turn')
    expect(await turn?.request.clone().json()).toEqual({
      question: 'Explain this chart',
      conversation_id: NEW_CONVERSATION.conversation_id,
      chart: {
        instrument_id: CHART.instrumentId,
        timeframe_seconds: 900,
        visible_from: CHART.visibleFrom,
        visible_to: CHART.visibleTo,
        session_mode: 'REGULAR_ONLY',
        scale_mode: 'PRICE',
      },
    })
  })

  it('lets the user take the chart out of the question and put it back', async () => {
    const calls = mockApi(CONNECTED)
    setAiChartContext(CHART)
    renderApp('/app')
    const { user, dialog } = await open()
    await user.click(await within(dialog).findByRole('button', { name: 'Remove chart context' }))
    expect(within(dialog).queryByText('AAPL')).toBeNull()
    answerTurn((request: Request) => {
      calls.push({ method: request.method, path: new URL(request.url).pathname, request })
      return Promise.resolve(streamResponse(done('General answer.')))
    })
    const box = within(dialog).getByRole('textbox', { name: 'Ask the research AI' })
    await user.type(box, 'In general?{Enter}')
    await within(dialog).findByText('General answer.')
    const turn = calls.find((c) => c.path === '/api/v1/ai/turn')
    expect(await turn?.request.clone().json()).toEqual({
      question: 'In general?',
      conversation_id: NEW_CONVERSATION.conversation_id,
    })
    await user.click(within(dialog).getByRole('button', { name: 'Add chart context' }))
    expect(within(dialog).getByText('AAPL')).toBeTruthy()
  })

  it('follows the chart while the panel is open', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { dialog } = await open()
    const context = await within(dialog).findByRole('group', { name: 'Context' })
    expect(context.textContent).toContain('No chart open')
    setAiChartContext(CHART)
    await waitFor(() => expect(context.textContent).toContain('AAPL'))
    setAiChartContext(null)
    await waitFor(() => expect(context.textContent).toContain('No chart open'))
  })
})

describe('suggested questions', () => {
  it('offers the chart questions over a chart and fills the box without sending', async () => {
    const calls = mockApi(CONNECTED)
    setAiChartContext(CHART)
    renderApp('/app')
    const { user, dialog } = await open()
    const list = await within(dialog).findByRole('list', { name: 'Suggested questions' })
    expect(
      within(list)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual([
      'Explain this chart',
      'Compare current RSI/MACD with price action',
      "Summarize today's verified events",
    ])
    await user.click(within(list).getByRole('button', { name: 'Explain this chart' }))
    const box = within(dialog).getByRole('textbox', { name: 'Ask the research AI' })
    expect((box as HTMLTextAreaElement).value).toBe('Explain this chart')
    expect(document.activeElement).toBe(box)
    expect(calls.some((c) => c.path === '/api/v1/ai/turn')).toBe(false) // the user still sends
  })

  it('offers only the question that needs no chart when none is open', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { dialog } = await open()
    const list = await within(dialog).findByRole('list', { name: 'Suggested questions' })
    expect(within(list).getAllByRole('button')).toHaveLength(1)
    expect(
      within(list).getByRole('button', { name: "Summarize today's verified events" }),
    ).toBeTruthy()
  })

  it('stops offering chart questions when the chart is taken out of the context', async () => {
    mockApi(CONNECTED)
    setAiChartContext(CHART)
    renderApp('/app')
    const { user, dialog } = await open()
    await user.click(await within(dialog).findByRole('button', { name: 'Remove chart context' }))
    const list = within(dialog).getByRole('list', { name: 'Suggested questions' })
    expect(within(list).queryByRole('button', { name: 'Explain this chart' })).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Add chart context' }))
    expect(within(list).getByRole('button', { name: 'Explain this chart' })).toBeTruthy()
  })

  it('goes away once a question has been asked', async () => {
    mockApi(CONNECTED)
    renderApp('/app')
    const { user, dialog } = await open()
    answerTurn(() => Promise.resolve(streamResponse(done('Fine.'))))
    const box = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    await user.type(box, 'Anything{Enter}')
    await within(dialog).findByText('Fine.')
    expect(within(dialog).queryByRole('list', { name: 'Suggested questions' })).toBeNull()
  })

  it('is not shown when the assistant is not connected', async () => {
    mockApi({
      ...BASE,
      'GET /api/v1/ai/status': { status: 200, body: { configured: false, model: null } },
    })
    renderApp('/app')
    const { dialog } = await open()
    await within(dialog).findByText('AI research is not connected yet.')
    expect(within(dialog).queryByRole('list', { name: 'Suggested questions' })).toBeNull()
  })
})

// ---- stored conversations (M10.43-M10.47) -------------------------------------------------------

const STORED = {
  ...NEW_CONVERSATION,
  conversation_id: '00000000-0000-0000-0000-0000000000c2',
  title: 'Apple filing',
  message_count: 2,
}
const EMPTY = {
  ...NEW_CONVERSATION,
  conversation_id: '00000000-0000-0000-0000-0000000000c3',
  title: 'New conversation',
  message_count: 0,
}
const STORED_CITATION = {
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
const STORED_DETAIL = {
  conversation: STORED,
  messages: [
    {
      message_id: '00000000-0000-0000-0000-000000000011',
      seq: 1,
      role: 'user',
      content: 'What did Apple file?',
      citations: null,
      run_id: null,
      created_at: '2026-10-30T10:00:00Z',
    },
    {
      message_id: '00000000-0000-0000-0000-000000000012',
      seq: 2,
      role: 'assistant',
      content: 'It filed a 10-K [E1].',
      citations: [STORED_CITATION],
      run_id: '00000000-0000-0000-0000-0000000000aa',
      created_at: '2026-10-30T10:00:01Z',
    },
  ],
}
const STORED_PATH = `/api/v1/ai/conversations/${STORED.conversation_id}`
const NOT_FOUND = {
  status: 404,
  body: { error: { code: 'RESOURCE_NOT_FOUND', message: 'Conversation not found.' } },
}
const WITH_STORED: Record<string, MockResponder> = {
  ...CONNECTED,
  'GET /api/v1/ai/conversations': { status: 200, body: { conversations: [STORED, EMPTY] } },
  [`GET ${STORED_PATH}`]: { status: 200, body: STORED_DETAIL },
}

async function selector(dialog: HTMLElement) {
  return (await within(dialog).findByRole('combobox', {
    name: 'Conversation',
  })) as HTMLSelectElement
}

function created(calls: ApiCall[]) {
  return calls.filter((c) => c.method === 'POST' && c.path === '/api/v1/ai/conversations')
}

describe('the conversation selector', () => {
  it('lists the stored conversations that have something in them, and a new one', async () => {
    mockApi(WITH_STORED)
    renderApp('/app')
    const { dialog } = await open()
    const box = await selector(dialog)
    await waitFor(() =>
      expect(Array.from(box.options).map((o) => o.textContent)).toEqual([
        'New conversation',
        'Apple filing',
      ]),
    )
    expect(box.value).toBe('')
  })

  it('opens a stored conversation with its answers and sources, and asks into it', async () => {
    const calls = mockApi(WITH_STORED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await selector(dialog)
    await waitFor(() => expect(box.options).toHaveLength(2))
    await user.selectOptions(box, STORED.conversation_id)
    expect(await within(dialog).findByText(/It filed a 10-K/)).toBeTruthy()
    expect(within(dialog).getByText('What did Apple file?')).toBeTruthy()
    expect(within(dialog).getByRole('link', { name: 'Source 1' })).toBeTruthy()
    expect(box.value).toBe(STORED.conversation_id)
    answerTurn((request) => {
      calls.push({ method: request.method, path: new URL(request.url).pathname, request })
      return Promise.resolve(streamResponse(done('A follow-up answer.')))
    })
    const input = within(dialog).getByRole('textbox', { name: 'Ask the research AI' })
    await user.type(input, 'And last year?{Enter}')
    await within(dialog).findByText('A follow-up answer.')
    const turn = calls.find((c) => c.path === '/api/v1/ai/turn')
    expect(await turn?.request.clone().json()).toEqual({
      question: 'And last year?',
      conversation_id: STORED.conversation_id,
    })
    expect(created(calls)).toHaveLength(0) // it already had a conversation
  })

  it('starts a new conversation when asked and leaves the stored one alone', async () => {
    const calls = mockApi(WITH_STORED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await selector(dialog)
    await waitFor(() => expect(box.options).toHaveLength(2))
    await user.selectOptions(box, STORED.conversation_id)
    await within(dialog).findByText(/It filed a 10-K/)
    await user.selectOptions(box, '')
    expect(within(dialog).queryByText(/It filed a 10-K/)).toBeNull()
    expect(box.value).toBe('')
    answerTurnWith(streamResponse(done('Fresh answer.')))
    const input = within(dialog).getByRole('textbox', { name: 'Ask the research AI' })
    await user.type(input, 'Something new{Enter}')
    await within(dialog).findByText('Fresh answer.')
    expect(created(calls)).toHaveLength(1) // the stored one was not reused
  })

  it('creates the conversation with the first question and keeps it for the next', async () => {
    const calls = mockApi(CONNECTED)
    renderApp('/app')
    const { user, dialog } = await open()
    const input = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    for (const [question, answer] of [
      ['First?', 'First answer.'],
      ['Second?', 'Second answer.'],
    ] as const) {
      answerTurn((request) => {
        calls.push({ method: request.method, path: new URL(request.url).pathname, request })
        return Promise.resolve(streamResponse(done(answer)))
      })
      await user.type(input, `${question}{Enter}`)
      await within(dialog).findByText(answer)
    }
    expect(created(calls)).toHaveLength(1)
    const bodies = await Promise.all(
      calls
        .filter((c) => c.path === '/api/v1/ai/turn')
        .map((c) => c.request.clone().json() as Promise<{ conversation_id: string }>),
    )
    expect(bodies.map((b) => b.conversation_id)).toEqual([
      NEW_CONVERSATION.conversation_id,
      NEW_CONVERSATION.conversation_id,
    ])
  })

  it('says so, and asks nothing, when the conversation cannot be created', async () => {
    const calls = mockApi({
      ...CONNECTED,
      'POST /api/v1/ai/conversations': {
        status: 429,
        body: {
          error: { code: 'RATE_LIMITED', message: 'x', details: { retry_after_seconds: 5 } },
        },
      },
    })
    renderApp('/app')
    const { user, dialog } = await open()
    const input = await within(dialog).findByRole('textbox', { name: 'Ask the research AI' })
    await user.type(input, 'Hello{Enter}')
    expect((await within(dialog).findByRole('alert')).textContent).toBe(
      'Too many requests. Try again in 5 seconds.',
    )
    expect(calls.some((c) => c.path === '/api/v1/ai/turn')).toBe(false)
  })

  it('says so when a stored conversation cannot be opened', async () => {
    mockApi({ ...WITH_STORED, [`GET ${STORED_PATH}`]: NOT_FOUND })
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await selector(dialog)
    await waitFor(() => expect(box.options).toHaveLength(2))
    await user.selectOptions(box, STORED.conversation_id)
    expect((await within(dialog).findByRole('alert')).textContent).toBe(
      'Could not open that conversation. Conversation not found.',
    )
    expect(box.value).toBe('')
  })

  it('returns to the conversation the panel was showing when it is opened again', async () => {
    mockApi(WITH_STORED)
    setActiveAiConversation(STORED.conversation_id)
    renderApp('/app')
    const { dialog } = await open()
    expect(await within(dialog).findByText(/It filed a 10-K/)).toBeTruthy()
    expect((await selector(dialog)).value).toBe(STORED.conversation_id)
  })

  it('forgets a remembered conversation that is gone', async () => {
    mockApi({ ...WITH_STORED, [`GET ${STORED_PATH}`]: NOT_FOUND })
    setActiveAiConversation(STORED.conversation_id)
    renderApp('/app')
    const { dialog } = await open()
    const box = await selector(dialog)
    await waitFor(() => expect(box.value).toBe(''))
    expect(within(dialog).queryByText(/It filed a 10-K/)).toBeNull()
  })

  it('cannot be switched while a turn is running', async () => {
    mockApi(WITH_STORED)
    renderApp('/app')
    const { user, dialog } = await open()
    const box = await selector(dialog)
    answerTurn(() => new Promise<Response>(() => undefined)) // never answers
    const input = within(dialog).getByRole('textbox', { name: 'Ask the research AI' })
    await user.type(input, 'Slow one{Enter}')
    await waitFor(() => expect(box.disabled).toBe(true))
  })
})

describe('renaming and deleting a conversation', () => {
  async function opened(routes: Record<string, MockResponder>) {
    const calls = mockApi(routes)
    renderApp('/app')
    const view = await open()
    const box = await selector(view.dialog)
    await waitFor(() => expect(box.options).toHaveLength(2))
    await view.user.selectOptions(box, STORED.conversation_id)
    await within(view.dialog).findByText(/It filed a 10-K/)
    return { ...view, box, calls }
  }

  it('offers rename and delete only for a stored conversation', async () => {
    mockApi(WITH_STORED)
    renderApp('/app')
    const { dialog } = await open()
    await selector(dialog)
    expect(within(dialog).queryByRole('button', { name: 'Rename' })).toBeNull()
    expect(within(dialog).queryByRole('button', { name: 'Delete' })).toBeNull()
  })

  it('renames it and shows the new title', async () => {
    let title = STORED.title
    const { user, dialog, box, calls } = await opened({
      ...WITH_STORED,
      'GET /api/v1/ai/conversations': () => ({
        status: 200,
        body: { conversations: [{ ...STORED, title }] },
      }),
      [`PATCH ${STORED_PATH}`]: () => {
        title = 'Apple 10-K'
        return { status: 200, body: { ...STORED, title } }
      },
    })
    await user.click(within(dialog).getByRole('button', { name: 'Rename' }))
    const field = within(dialog).getByRole('textbox', { name: 'Conversation title' })
    expect((field as HTMLInputElement).value).toBe('Apple filing')
    await user.clear(field)
    await user.type(field, 'Apple 10-K')
    await user.click(within(dialog).getByRole('button', { name: 'Save title' }))
    await waitFor(() =>
      expect(Array.from(box.options).map((o) => o.textContent)).toContain('Apple 10-K'),
    )
    expect(within(dialog).queryByRole('textbox', { name: 'Conversation title' })).toBeNull()
    const patch = calls.find((c) => c.method === 'PATCH')
    expect(await patch?.request.clone().json()).toEqual({ title: 'Apple 10-K' })
  })

  it('does not save a blank title and can be cancelled', async () => {
    const { user, dialog, calls } = await opened(WITH_STORED)
    await user.click(within(dialog).getByRole('button', { name: 'Rename' }))
    const field = within(dialog).getByRole('textbox', { name: 'Conversation title' })
    await user.clear(field)
    expect(
      (within(dialog).getByRole('button', { name: 'Save title' }) as HTMLButtonElement).disabled,
    ).toBe(true)
    await user.type(field, '   {Enter}') // Enter in the field must not get round the disabled button
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(within(dialog).queryByRole('textbox', { name: 'Conversation title' })).toBeNull()
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })

  it('says why a rename failed and keeps the form open', async () => {
    const { user, dialog } = await opened({
      ...WITH_STORED,
      [`PATCH ${STORED_PATH}`]: {
        status: 422,
        body: { error: { code: 'VALIDATION_ERROR', message: 'a title is at most 120 characters' } },
      },
    })
    await user.click(within(dialog).getByRole('button', { name: 'Rename' }))
    await user.type(within(dialog).getByRole('textbox', { name: 'Conversation title' }), 'x')
    await user.click(within(dialog).getByRole('button', { name: 'Save title' }))
    expect((await within(dialog).findByRole('alert')).textContent).toBe(
      'Could not rename it. a title is at most 120 characters',
    )
    expect(within(dialog).getByRole('textbox', { name: 'Conversation title' })).toBeTruthy()
  })

  it('asks before deleting, and keeping it changes nothing', async () => {
    const { user, dialog, calls } = await opened(WITH_STORED)
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    const group = within(dialog).getByRole('group', { name: 'Delete this conversation?' })
    expect(group.textContent).toContain('Apple filing')
    await user.click(within(group).getByRole('button', { name: 'Keep it' }))
    expect(within(dialog).queryByRole('group', { name: 'Delete this conversation?' })).toBeNull()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    expect(within(dialog).getByText(/It filed a 10-K/)).toBeTruthy()
  })

  it('deletes it, leaves the screen empty and takes it out of the list', async () => {
    let archived = false
    const { user, dialog, box, calls } = await opened({
      ...WITH_STORED,
      'GET /api/v1/ai/conversations': () => ({
        status: 200,
        body: { conversations: archived ? [] : [STORED] },
      }),
      [`DELETE ${STORED_PATH}`]: () => {
        archived = true
        return { status: 204 }
      },
    })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await user.click(within(dialog).getByRole('button', { name: 'Delete conversation' }))
    await waitFor(() => expect(within(dialog).queryByText(/It filed a 10-K/)).toBeNull())
    await waitFor(() =>
      expect(Array.from(box.options).map((o) => o.textContent)).toEqual(['New conversation']),
    )
    expect(box.value).toBe('')
    expect(calls.some((c) => c.method === 'DELETE' && c.path === STORED_PATH)).toBe(true)
  })

  it('says why a delete failed and leaves the conversation open', async () => {
    const { user, dialog } = await opened({ ...WITH_STORED, [`DELETE ${STORED_PATH}`]: NOT_FOUND })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await user.click(within(dialog).getByRole('button', { name: 'Delete conversation' }))
    expect((await within(dialog).findByRole('alert')).textContent).toBe(
      'Could not delete it. Conversation not found.',
    )
    expect(within(dialog).getByText(/It filed a 10-K/)).toBeTruthy()
    // the question stays asked, so the user can try again or change their mind
    expect(within(dialog).getByRole('group', { name: 'Delete this conversation?' })).toBeTruthy()
  })
})

// The next GET of a run's events is answered by `reply`; everything else goes to the routes.
function answerRun(runId: string, reply: (request: Request) => Promise<Response>): Request[] {
  const routes = fetchMock.getMockImplementation()
  const reads: Request[] = []
  fetchMock.mockImplementation((input: Request | string) => {
    const request = typeof input === 'string' ? new Request(input) : input
    const isRead =
      request.method === 'GET' &&
      new URL(request.url).pathname === `/api/v1/ai/runs/${runId}/events`
    if (isRead) {
      reads.push(request)
      return reply(request)
    }
    return routes ? routes(input) : Promise.reject(new Error('unmocked request'))
  })
  return reads
}

function held(): {
  body: ReadableStream<Uint8Array>
  push: (text: string) => void
  fail: () => void
} {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
    },
  })
  return {
    body,
    push: (text) => controller.enqueue(encoder.encode(text)),
    fail: () => controller.error(new DOMException('aborted', 'AbortError')),
  }
}

// a reply fed by hand that ends with an error if the request is aborted, like a real fetch
function liveStream(request: Request, feed: ReturnType<typeof held>): Promise<Response> {
  request.signal.addEventListener('abort', feed.fail)
  return Promise.resolve(
    new Response(feed.body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
  )
}

describe('a run that was still going when the panel was closed', () => {
  const RUN_ID = '00000000-0000-0000-0000-0000000000bb'
  const numbered = (...parts: unknown[]) =>
    parts.map((part, index) => frame({ ...(part as object), sequence: index + 1 }))
  const answered = (content: string) => ({
    type: 'message.completed',
    content,
    finish_reason: 'stop',
    citations: [],
    insufficient_evidence: false,
  })
  const remember = (question: string, conversationId: string | null = STORED.conversation_id) =>
    setActiveRun({ runId: RUN_ID, question, conversationId })

  it('is picked up again when the panel is reopened, below the stored conversation', async () => {
    mockApi(WITH_STORED)
    setActiveAiConversation(STORED.conversation_id)
    remember('And what about this quarter?')
    const reads = answerRun(RUN_ID, () =>
      Promise.resolve(
        streamResponse(
          ...numbered(
            { type: 'run.started', run_id: RUN_ID },
            { type: 'message.delta', text: 'It filed ' },
            answered('It filed a 10-Q.'),
          ),
        ),
      ),
    )
    renderApp('/app')
    const { dialog } = await open()
    expect(await within(dialog).findByText('It filed a 10-Q.')).toBeTruthy()
    expect(within(dialog).getByText('And what about this quarter?')).toBeTruthy()
    expect(within(dialog).getByText(/It filed a 10-K/)).toBeTruthy() // the stored exchange is kept
    expect(reads).toHaveLength(1)
    expect(new URL(reads[0]?.url ?? '').search).toBe('?after=0')
    expect(getActiveRun()).toBeNull()
  })

  it('shows Stop while it is read, and stopping it tells the server', async () => {
    const calls = mockApi({
      ...WITH_STORED,
      [`POST /api/v1/ai/runs/${RUN_ID}/cancel`]: {
        status: 202,
        body: { run_id: RUN_ID, state: 'STOPPED' },
      },
    })
    setActiveAiConversation(STORED.conversation_id)
    remember('Still working?')
    const feed = held()
    answerRun(RUN_ID, (request) => liveStream(request, feed))
    renderApp('/app')
    const { user, dialog } = await open()
    const stop = await within(dialog).findByRole('button', { name: 'Stop' })
    feed.push(frame({ type: 'run.started', run_id: RUN_ID, sequence: 1 }))
    feed.push(frame({ type: 'message.delta', text: 'Half way', sequence: 2 }))
    expect(await within(dialog).findByText('Half way')).toBeTruthy()
    await user.click(stop)
    expect(await within(dialog).findByText('Stopped.')).toBeTruthy()
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'POST' && c.path === `/api/v1/ai/runs/${RUN_ID}/cancel`),
      ).toBe(true),
    )
    expect(getActiveRun()).toBeNull()
  })

  it('is not shown twice when its answer is already in the stored conversation', async () => {
    mockApi(WITH_STORED)
    setActiveAiConversation(STORED.conversation_id)
    // the run id of the stored answer: the run finished while the panel was closed
    setActiveRun({
      runId: '00000000-0000-0000-0000-0000000000aa',
      question: 'What did Apple file?',
      conversationId: STORED.conversation_id,
    })
    const reads = answerRun('00000000-0000-0000-0000-0000000000aa', () =>
      Promise.reject(new Error('must not be read')),
    )
    renderApp('/app')
    const { dialog } = await open()
    expect(await within(dialog).findByText(/It filed a 10-K/)).toBeTruthy()
    await waitFor(() => expect(getActiveRun()).toBeNull())
    expect(within(dialog).getAllByText('What did Apple file?')).toHaveLength(1)
    expect(reads).toHaveLength(0)
  })

  it('belongs to its conversation: another one does not pick it up', async () => {
    mockApi(WITH_STORED)
    setActiveAiConversation(STORED.conversation_id)
    remember('Elsewhere?', '00000000-0000-0000-0000-0000000000dd')
    const reads = answerRun(RUN_ID, () => Promise.reject(new Error('must not be read')))
    renderApp('/app')
    const { dialog } = await open()
    expect(await within(dialog).findByText(/It filed a 10-K/)).toBeTruthy()
    expect(within(dialog).queryByText('Elsewhere?')).toBeNull()
    expect(reads).toHaveLength(0)
  })

  it('leaves no trace, and no complaint, when the server no longer has the run', async () => {
    mockApi(WITH_STORED)
    setActiveAiConversation(STORED.conversation_id)
    remember('Long gone?')
    const reads = answerRun(RUN_ID, () =>
      Promise.resolve(
        new Response(
          JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'Run not found.' } }),
          { status: 404, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    )
    renderApp('/app')
    const { dialog } = await open()
    expect(await within(dialog).findByText(/It filed a 10-K/)).toBeTruthy()
    await waitFor(() => expect(getActiveRun()).toBeNull())
    expect(reads).toHaveLength(1)
    expect(within(dialog).queryByText('Long gone?')).toBeNull()
    expect(within(dialog).queryByText(/connection was lost/)).toBeNull()
  })

  it('goes on while the panel is closed, and the reopened panel reads it from the start', async () => {
    const calls = mockApi({
      ...CONNECTED,
      [`GET /api/v1/ai/conversations/${NEW_CONVERSATION.conversation_id}`]: {
        status: 200,
        body: { conversation: NEW_CONVERSATION, messages: [] },
      },
    })
    renderApp('/app')
    const first = await open()
    const box = await within(first.dialog).findByRole('textbox', { name: 'Ask the research AI' })
    const feed = held()
    answerTurn((request) => {
      calls.push({ method: request.method, path: new URL(request.url).pathname, request })
      return liveStream(request, feed)
    })
    await first.user.type(box, 'A slow question{Enter}')
    await within(first.dialog).findByRole('button', { name: 'Stop' })
    feed.push(frame({ type: 'run.started', run_id: RUN_ID, sequence: 1 }))
    feed.push(frame({ type: 'message.delta', text: 'So far', sequence: 2 }))
    expect(await within(first.dialog).findByText('So far')).toBeTruthy()
    await first.user.click(within(first.dialog).getByRole('button', { name: 'Close' }))
    await waitFor(() =>
      expect(screen.queryByRole('complementary', { name: 'AI Research' })).toBeNull(),
    )
    expect(getActiveRun()?.runId).toBe(RUN_ID)

    const reads = answerRun(RUN_ID, () =>
      Promise.resolve(
        streamResponse(
          ...numbered(
            { type: 'run.started', run_id: RUN_ID },
            { type: 'message.delta', text: 'So far' },
            answered('So far, so good.'),
          ),
        ),
      ),
    )
    const second = await open()
    expect(await within(second.dialog).findByText('So far, so good.')).toBeTruthy()
    expect(within(second.dialog).getAllByText('A slow question')).toHaveLength(1)
    expect(reads).toHaveLength(1)
    const turns = calls.filter((c) => c.method === 'POST' && c.path === '/api/v1/ai/turn')
    expect(turns).toHaveLength(1) // reopening never asks the model again
  })
})
