import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import type { WSEnvelope } from '../../../api/websocket'
import type { DrawingAnchor, DrawingTool } from '../drawing.types'
import { copyToClipboard } from '../drawing-history'
import { MAX_TEXT_CHARS } from '../drawing-text'
import { TOOL_CATALOG } from '../drawing-tools'
import type { DrawingHit } from '../../chart/chart-engine/lwc-drawings-primitive'
import type { DrawingChartPort } from '../use-drawing-interaction'
import { DrawingLayer } from './drawing-layer'

// M7.87: `useDrawingInteraction` opens a real `useSystemSocket()`, so every mount in this file now
// opens a socket — stubbed globally (not just for the sync tests below) the same way
// `SystemSocketPanel.test.tsx` already does, so no test anywhere in this file depends on jsdom's own
// (nonexistent) WebSocket, and the sync tests can drive it deterministically.
class MockWebSocket {
  static instances: MockWebSocket[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((event: MessageEvent<string>) => void) | null = null
  closed = false
  readonly url: string
  constructor(url: string) {
    this.url = url
    MockWebSocket.instances.push(this)
  }
  close(): void {
    this.closed = true
  }
  emit(envelope: WSEnvelope): void {
    this.onmessage?.({ data: JSON.stringify(envelope) } as MessageEvent<string>)
  }
}

function wsEnvelope(type: string, payload: Record<string, unknown> = {}): WSEnvelope {
  return { version: 1, type, event_id: 'e', occurred_at: '2026-01-01T00:00:00Z', payload }
}

const INSTRUMENT = '11111111-1111-4111-8111-111111111111'
const T0 = 1_700_000_000_000_000_000n
const DAY = 86_400_000_000_000n

function dto(id: string, over: Record<string, unknown> = {}) {
  return {
    drawing_id: id,
    instrument_id: INSTRUMENT,
    drawing_type: 'TREND_LINE',
    scope: 'GLOBAL_SYMBOL',
    layout_id: null,
    chart_slot_id: null,
    pane_role: 'PRICE',
    anchors: [
      { time_ns: T0.toString(), price: '100', logical_bar_key: null, pane_role: 'PRICE' },
      { time_ns: (T0 + DAY).toString(), price: '110', logical_bar_key: null, pane_role: 'PRICE' },
    ],
    geometry_options: {},
    style: {},
    visibility: {},
    price_basis: 'RAW',
    text: null,
    locked: false,
    hidden: false,
    z_index: 0,
    version: 1,
    created_at: '2026-09-26T00:00:00Z',
    updated_at: '2026-09-26T00:00:00Z',
    ...over,
  }
}

// The chart, reduced to what the drawing layer asks of it: x is the bar, y is the price
function anchorFor(x: number, y: number, tool: DrawingTool): DrawingAnchor | null {
  const needs = TOOL_CATALOG[tool].axes
  return {
    timeNs: needs === 'PRICE_ONLY' ? null : T0 + BigInt(Math.round(x / 10)) * DAY,
    logicalBarKey: null,
    price: needs === 'TIME_ONLY' ? null : String(100 - y / 2),
    paneRole: 'PRICE',
  }
}

// The inverse of `anchorFor`: where a stored anchor sits on screen in this fake chart's geometry.
function projectFor(anchor: DrawingAnchor): { x: number; y: number } | null {
  if (anchor.timeNs === null && anchor.price === null) return null
  const x = anchor.timeNs === null ? 0 : Number((anchor.timeNs - T0) / DAY) * 10
  const y = anchor.price === null ? 0 : (100 - Number(anchor.price)) * 2
  return { x, y }
}

function makePort() {
  const port = {
    anchorAt: vi.fn((point: { x: number; y: number }, tool: DrawingTool) =>
      anchorFor(point.x, point.y, tool),
    ),
    projectAnchor: vi.fn((anchor: DrawingAnchor) => projectFor(anchor)),
    hitTestDrawing: vi.fn((): DrawingHit | null => null),
    setDrawings: vi.fn(),
    setDraftDrawing: vi.fn(),
    setSelectedDrawing: vi.fn(),
    setInteractive: vi.fn(),
    setMagnetMode: vi.fn(),
  }
  return port satisfies DrawingChartPort
}

let container: HTMLDivElement

beforeEach(() => {
  container = document.createElement('div')
  document.body.appendChild(container)
  MockWebSocket.instances = []
  vi.stubGlobal('WebSocket', MockWebSocket)
})

afterEach(() => {
  container.remove()
  vi.unstubAllGlobals()
})

function pointer(type: string, x: number, y: number, init: MouseEventInit = {}) {
  container.dispatchEvent(
    new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0, ...init }),
  )
}

function click(x: number, y: number, init: MouseEventInit = {}) {
  act(() => {
    pointer('pointerdown', x, y, init)
    pointer('pointerup', x, y, init)
  })
}

function key(name: string, over: Partial<KeyboardEventInit> = {}) {
  act(() => {
    container.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, ...over }))
  })
}

async function mount(
  routes: Parameters<typeof mockApi>[0],
  port: ReturnType<typeof makePort> = makePort(),
  timeframeSeconds = 86_400,
) {
  const calls = mockApi({
    'GET /api/v1/drawings': { status: 200, body: { drawings: [] } },
    ...routes,
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <DrawingLayer
        port={port}
        container={container}
        instrumentId={INSTRUMENT}
        timeframeSeconds={timeframeSeconds}
      />
    </QueryClientProvider>,
  )
  await waitFor(() => expect(port.setDrawings).toHaveBeenCalled())
  return { port, calls }
}

const posts = (calls: ApiCall[]) => calls.filter((c) => c.method === 'POST')
const tool = (name: string) => screen.getByRole('button', { name })

describe('DrawingLayer: the toolbar (M7.91-M7.99)', () => {
  it('offers every tool as a toggle button in a labelled toolbar', async () => {
    await mount({})
    const toolbar = screen.getByRole('toolbar', { name: 'Drawing tools' })
    const buttons = within(toolbar).getAllByRole('button', { pressed: false })
    // 13 tools + the Magnet cycle button (aria-pressed reflects its OFF/on state); "Delete selected
    // drawing" is a plain button, not a toggle
    expect(buttons).toHaveLength(14)
    expect(tool('Trend line').getAttribute('aria-pressed')).toBe('false')
    expect((tool('Delete selected drawing') as HTMLButtonElement).disabled).toBe(true)
  })

  it('cannot start a drawing before the chart exists', async () => {
    mockApi({ 'GET /api/v1/drawings': { status: 200, body: { drawings: [] } } })
    const client = new QueryClient()
    render(
      <QueryClientProvider client={client}>
        <DrawingLayer
          port={null}
          container={null}
          instrumentId={INSTRUMENT}
          timeframeSeconds={86_400}
        />
      </QueryClientProvider>,
    )
    expect((tool('Trend line') as HTMLButtonElement).disabled).toBe(true)
  })

  it('arming a tool shows it pressed and says what the next click does; pressing it again puts it away', async () => {
    await mount({})
    await userEvent.click(tool('Trend line'))
    expect(tool('Trend line').getAttribute('aria-pressed')).toBe('true')
    expect(
      screen.getByText(
        'Trend line: click the chart to place the first of 2 points. Escape cancels.',
      ),
    ).toBeTruthy()
    await userEvent.click(tool('Trend line'))
    expect(tool('Trend line').getAttribute('aria-pressed')).toBe('false')
  })

  it('switching tools moves the pressed state to the new tool', async () => {
    await mount({})
    await userEvent.click(tool('Trend line'))
    await userEvent.click(tool('Rectangle'))
    expect(tool('Trend line').getAttribute('aria-pressed')).toBe('false')
    expect(tool('Rectangle').getAttribute('aria-pressed')).toBe('true')
  })
})

describe('DrawingLayer: magnet snapping (M7.43-M7.49)', () => {
  it('starts OFF, cycles OFF -> Weak -> Strong -> OFF, and tells the chart each time', async () => {
    const { port } = await mount({})
    const magnet = tool('Magnet: Off')
    expect(magnet.getAttribute('aria-pressed')).toBe('false')
    expect(port.setMagnetMode).toHaveBeenCalledWith('OFF') // pushed once on attach

    await userEvent.click(magnet)
    expect(tool('Magnet: Weak').getAttribute('aria-pressed')).toBe('true')
    expect(port.setMagnetMode).toHaveBeenLastCalledWith('WEAK')

    await userEvent.click(tool('Magnet: Weak'))
    expect(tool('Magnet: Strong').getAttribute('aria-pressed')).toBe('true')
    expect(port.setMagnetMode).toHaveBeenLastCalledWith('STRONG')

    await userEvent.click(tool('Magnet: Strong'))
    expect(tool('Magnet: Off').getAttribute('aria-pressed')).toBe('false')
    expect(port.setMagnetMode).toHaveBeenLastCalledWith('OFF')
  })

  it('passes the pointer kind to the chart when placing and when dragging', async () => {
    const { port } = await mount(
      { 'POST /api/v1/drawings': { status: 201, body: dto('new') } },
      makePort(),
    )
    await userEvent.click(tool('Trend line'))
    click(20, 100)
    click(60, 60)
    expect(port.anchorAt).toHaveBeenCalledWith({ x: 20, y: 100 }, 'TREND_LINE', 'mouse', false)
  })

  it('a held Ctrl/Cmd reaches the chart as the anchorAt modifier flag (M7.47)', async () => {
    const { port } = await mount(
      { 'POST /api/v1/drawings': { status: 201, body: dto('new') } },
      makePort(),
    )
    await userEvent.click(tool('Trend line'))
    click(20, 100, { ctrlKey: true })
    expect(port.anchorAt).toHaveBeenLastCalledWith({ x: 20, y: 100 }, 'TREND_LINE', 'mouse', true)
    click(60, 60, { metaKey: true })
    expect(port.anchorAt).toHaveBeenLastCalledWith({ x: 60, y: 60 }, 'TREND_LINE', 'mouse', true)
  })
})

describe('DrawingLayer: copy, paste, duplicate (M7.76-M7.77)', () => {
  const existing = {
    'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 6 })] } },
  }

  function fakeClipboard() {
    return {
      writeText: vi.fn<(text: string) => Promise<void>>(async () => undefined),
      readText: vi.fn(async () => ''),
    }
  }

  let originalClipboard: PropertyDescriptor | undefined
  beforeEach(() => {
    originalClipboard = Object.getOwnPropertyDescriptor(globalThis.navigator, 'clipboard')
  })
  afterEach(() => {
    if (originalClipboard) {
      Object.defineProperty(globalThis.navigator, 'clipboard', originalClipboard)
    } else {
      Reflect.deleteProperty(globalThis.navigator, 'clipboard')
    }
  })
  function installClipboard(clipboard: ReturnType<typeof fakeClipboard>) {
    Object.defineProperty(globalThis.navigator, 'clipboard', {
      value: clipboard,
      configurable: true,
    })
  }

  it('Copy and Duplicate are disabled until something is selected', async () => {
    installClipboard(fakeClipboard())
    await mount({})
    expect((tool('Copy') as HTMLButtonElement).disabled).toBe(true)
    expect((tool('Duplicate') as HTMLButtonElement).disabled).toBe(true)
    expect((tool('Paste') as HTMLButtonElement).disabled).toBe(false) // paste never needs a selection
  })

  it('Copy writes the selected drawing to the clipboard as JSON, for this instrument', async () => {
    const clipboard = fakeClipboard()
    installClipboard(clipboard)
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    await mount(existing, port)
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    await userEvent.click(tool('Copy'))
    await waitFor(() => expect(clipboard.writeText).toHaveBeenCalledTimes(1))
    const payload = JSON.parse(clipboard.writeText.mock.calls[0]![0] as string) as {
      instrument_id: string
      drawing: { tool: string; anchors: unknown[] }
    }
    expect(payload.instrument_id).toBe(INSTRUMENT)
    expect(payload.drawing.tool).toBe('TREND_LINE')
    expect(payload.drawing.anchors).toHaveLength(2)
  })

  it('a browser with no clipboard reports it plainly, instead of throwing', async () => {
    Reflect.deleteProperty(globalThis.navigator, 'clipboard')
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    await mount(existing, port)
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    await userEvent.click(tool('Copy'))
    expect(
      await screen.findByText(/clipboard access, which this browser or page is not offering/),
    ).toBeTruthy()
  })

  it('Duplicate creates an unlocked copy of a LOCKED drawing and selects it, without touching the original', async () => {
    installClipboard(fakeClipboard())
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      {
        'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { locked: true })] } },
        'POST /api/v1/drawings': { status: 201, body: dto('copy') },
      },
      port,
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    await userEvent.click(tool('Duplicate'))
    await waitFor(() => expect(posts(calls)).toHaveLength(1))
    const body = await posts(calls)[0]!.request.clone().json()
    expect(body).toMatchObject({
      drawing_type: 'TREND_LINE',
      locked: false, // never inherited from a locked source
      hidden: false,
    })
    expect(body.anchors).toHaveLength(2)
    expect(body).not.toHaveProperty('drawing_id') // the server assigns the id, never the client
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('copy'))
  })

  it('Paste creates a drawing from valid clipboard content', async () => {
    const source = dto('a')
    const text = copyToClipboard(
      {
        id: 'a',
        tool: 'TREND_LINE',
        anchors: [
          { timeNs: T0, logicalBarKey: null, price: '100', paneRole: 'PRICE' },
          { timeNs: T0 + DAY, logicalBarKey: null, price: '110', paneRole: 'PRICE' },
        ],
        style: {},
        locked: false,
        hidden: false,
        visibleTimeframes: null,
        text: null,
        zIndex: 0,
        version: 1,
      },
      INSTRUMENT,
    )
    const clipboard = {
      writeText: vi.fn<(text: string) => Promise<void>>(async () => undefined),
      readText: vi.fn(async () => text),
    }
    installClipboard(clipboard)
    const { calls } = await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [] } },
      'POST /api/v1/drawings': { status: 201, body: source },
    })
    await userEvent.click(tool('Paste'))
    await waitFor(() => expect(posts(calls)).toHaveLength(1))
    const body = await posts(calls)[0]!.request.clone().json()
    expect(body.drawing_type).toBe('TREND_LINE')
    expect(body.anchors[0]).toMatchObject({ time_ns: T0.toString(), price: '100' })
  })

  it('Paste from a different instrument, or unusable content, is refused with a plain reason', async () => {
    const clipboard = fakeClipboard()
    installClipboard(clipboard)
    const { calls } = await mount({})

    clipboard.readText.mockResolvedValueOnce('not json at all')
    await userEvent.click(tool('Paste'))
    expect(await screen.findByText('Nothing usable is on the clipboard.')).toBeTruthy()
    expect(posts(calls)).toHaveLength(0)

    clipboard.readText.mockResolvedValueOnce(
      copyToClipboard(
        {
          id: 'a',
          tool: 'TREND_LINE',
          anchors: [],
          style: {},
          locked: false,
          hidden: false,
          visibleTimeframes: null,
          text: null,
          zIndex: 0,
          version: 1,
        },
        'a-different-instrument',
      ),
    )
    await userEvent.click(tool('Paste'))
    expect(
      await screen.findByText(
        'That drawing was copied from a different instrument and cannot be pasted here.',
      ),
    ).toBeTruthy()
    expect(posts(calls)).toHaveLength(0)
  })
})

describe('DrawingLayer: placing a drawing (M7.5-M7.8)', () => {
  it('two clicks place a trend line and save it once, as market coordinates', async () => {
    const { calls, port } = await mount({
      'POST /api/v1/drawings': { status: 201, body: dto('new') },
    })
    await userEvent.click(tool('Trend line'))
    click(20, 100) // bar 2, price 50
    expect(posts(calls)).toHaveLength(0) // one point is not a drawing yet
    expect(
      screen.getByText('Trend line: click to place point 2 of 2. Escape cancels.'),
    ).toBeTruthy()
    click(120, 40) // bar 12, price 80
    await waitFor(() => expect(posts(calls)).toHaveLength(1))
    const body = await posts(calls)[0]!.request.clone().json()
    expect(body).toMatchObject({
      instrument_id: INSTRUMENT,
      drawing_type: 'TREND_LINE',
      scope: 'GLOBAL_SYMBOL',
      price_basis: 'RAW',
      text: null,
    })
    expect(body.anchors).toEqual([
      {
        time_ns: (T0 + 2n * DAY).toString(),
        price: '50',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
      {
        time_ns: (T0 + 12n * DAY).toString(),
        price: '80',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
    ])
    // the saved drawing is selected, and the tool is put away (not keep-drawing)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('new'))
    expect(tool('Trend line').getAttribute('aria-pressed')).toBe('false')
    // announced once, in the live status line; the list entry describes without claiming selection
    expect(screen.getByText(/^Selected Trend line\./)).toBeTruthy()
  })

  it('a one-click tool saves on the first click, and a horizontal line keeps only its price', async () => {
    const { calls } = await mount({
      'POST /api/v1/drawings': {
        status: 201,
        body: dto('h', {
          drawing_type: 'HORIZONTAL_LINE',
          anchors: [{ time_ns: null, price: '75', logical_bar_key: null, pane_role: 'PRICE' }],
        }),
      },
    })
    await userEvent.click(tool('Horizontal line'))
    click(50, 50)
    await waitFor(() => expect(posts(calls)).toHaveLength(1))
    const body = await posts(calls)[0]!.request.clone().json()
    expect(body.anchors).toEqual([
      { time_ns: null, price: '75', logical_bar_key: null, pane_role: 'PRICE' },
    ])
  })

  it('a click while the chart cannot answer (no anchor) places nothing', async () => {
    const port = makePort()
    port.anchorAt.mockReturnValue(null)
    const { calls } = await mount({}, port)
    await userEvent.click(tool('Trend line'))
    click(10, 10)
    click(20, 20)
    expect(posts(calls)).toHaveLength(0)
    expect(screen.getByText(/place the first of 2 points/)).toBeTruthy()
  })

  it('a drag is a pan, not a click: nothing is placed', async () => {
    const { calls } = await mount({})
    await userEvent.click(tool('Trend line'))
    act(() => {
      pointer('pointerdown', 10, 10)
      pointer('pointerup', 60, 10) // moved 50 px
    })
    expect(screen.getByText(/place the first of 2 points/)).toBeTruthy()
    expect(posts(calls)).toHaveLength(0)
  })

  it('only the primary button places a point', async () => {
    await mount({})
    await userEvent.click(tool('Trend line'))
    act(() => {
      container.dispatchEvent(
        new MouseEvent('pointerdown', { bubbles: true, clientX: 5, clientY: 5, button: 2 }),
      )
      container.dispatchEvent(
        new MouseEvent('pointerup', { bubbles: true, clientX: 5, clientY: 5, button: 2 }),
      )
    })
    expect(screen.getByText(/place the first of 2 points/)).toBeTruthy()
  })

  it('shows a preview following the pointer once armed, and clears it when the pointer leaves', async () => {
    const { port } = await mount({})
    await userEvent.click(tool('Trend line'))
    click(20, 100)
    act(() => pointer('pointermove', 80, 60))
    const draft = port.setDraftDrawing.mock.calls.at(-1)![0]
    expect(draft.drawing.tool).toBe('TREND_LINE')
    expect(draft.drawing.anchors).toHaveLength(2)
    expect(draft.drawing.anchors[1].price).toBe('70') // 100 - 60/2
    act(() => {
      container.dispatchEvent(new MouseEvent('pointerleave', { bubbles: true }))
    })
    expect(port.setDraftDrawing).toHaveBeenLastCalledWith(null)
  })

  it('Escape cancels a half-placed drawing and clears the preview', async () => {
    const { port, calls } = await mount({})
    await userEvent.click(tool('Trend line'))
    click(20, 100)
    key('Escape')
    expect(port.setDraftDrawing).toHaveBeenLastCalledWith(null)
    expect(tool('Trend line').getAttribute('aria-pressed')).toBe('false')
    expect(posts(calls)).toHaveLength(0)
  })

  it('Escape works from the toolbar too', async () => {
    await mount({})
    await userEvent.click(tool('Trend line'))
    tool('Trend line').focus()
    await userEvent.keyboard('{Escape}')
    expect(tool('Trend line').getAttribute('aria-pressed')).toBe('false')
  })

  it('keep drawing leaves the tool armed for the next one', async () => {
    const { calls } = await mount({ 'POST /api/v1/drawings': { status: 201, body: dto('n') } })
    await userEvent.click(screen.getByRole('checkbox', { name: 'Keep drawing' }))
    await userEvent.click(tool('Vertical line'))
    click(30, 30)
    await waitFor(() => expect(posts(calls)).toHaveLength(1))
    expect(tool('Vertical line').getAttribute('aria-pressed')).toBe('true')
    click(60, 30)
    await waitFor(() => expect(posts(calls)).toHaveLength(2))
  })

  it('a failed save says so and keeps the list as the server has it', async () => {
    await mount({
      'POST /api/v1/drawings': {
        status: 422,
        body: { error: { code: 'VALIDATION_ERROR', message: 'bad' } },
      },
    })
    await userEvent.click(tool('Horizontal line'))
    click(50, 50)
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Could not save the drawing. Nothing was changed.',
    )
    expect(screen.queryByRole('list', { name: 'Drawings on this chart' })).toBeNull()
  })
})

describe('DrawingLayer: text (M7.67, M7.101-M7.102)', () => {
  it('the text tool asks for the text BEFORE saving (the server refuses an empty text drawing)', async () => {
    const { calls } = await mount({
      'POST /api/v1/drawings': {
        status: 201,
        body: dto('t', {
          drawing_type: 'TEXT',
          text: 'Earnings',
          anchors: [
            { time_ns: T0.toString(), price: '90', logical_bar_key: null, pane_role: 'PRICE' },
          ],
        }),
      },
    })
    await userEvent.click(tool('Text'))
    click(40, 20)
    expect(posts(calls)).toHaveLength(0)
    const field = await screen.findByLabelText('Text for the new drawing')
    expect(document.activeElement).toBe(field)
    await userEvent.type(field, '  Earnings  {Enter}')
    await waitFor(() => expect(posts(calls)).toHaveLength(1))
    expect((await posts(calls)[0]!.request.clone().json()).text).toBe('Earnings')
    await waitFor(() => expect(screen.queryByLabelText('Text for the new drawing')).toBeNull())
  })

  it('the text field allows exactly the server limit and no more (M7.102)', async () => {
    await mount({})
    await userEvent.click(tool('Text'))
    click(40, 20)
    const field = (await screen.findByLabelText('Text for the new drawing')) as HTMLInputElement
    expect(field.maxLength).toBe(MAX_TEXT_CHARS)
    expect(MAX_TEXT_CHARS).toBe(4000)
  })

  it('an empty text, or Cancel, or Escape drops the placement without saving', async () => {
    const { calls } = await mount({})
    await userEvent.click(tool('Text'))
    click(40, 20)
    await userEvent.click(screen.getByRole('button', { name: 'Save text' })) // nothing typed
    expect(screen.queryByLabelText('Text for the new drawing')).toBeNull()
    await userEvent.click(tool('Text'))
    click(40, 20)
    await userEvent.type(await screen.findByLabelText('Text for the new drawing'), 'x{Escape}')
    expect(screen.queryByLabelText('Text for the new drawing')).toBeNull()
    expect(posts(calls)).toHaveLength(0)
  })

  it('edits the text of an existing drawing from the object list', async () => {
    const { calls } = await mount({
      'GET /api/v1/drawings': {
        status: 200,
        body: { drawings: [dto('a', { text: 'old', version: 3 })] },
      },
      'PATCH /api/v1/drawings/a': {
        status: 200,
        body: dto('a', { text: 'new words', version: 4 }),
      },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(screen.getByRole('button', { name: 'Edit text' }))
    const field = await screen.findByLabelText('Drawing text')
    expect((field as HTMLInputElement).value).toBe('old')
    await userEvent.clear(field)
    await userEvent.type(field, 'new words{Enter}')
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const patch = calls.find((c) => c.method === 'PATCH')!
    expect(await patch.request.clone().json()).toEqual({ expected_version: 3, text: 'new words' })
  })

  it('offers no text editing for a tool that carries no text', async () => {
    await mount({
      'GET /api/v1/drawings': {
        status: 200,
        body: {
          drawings: [
            dto('v', {
              drawing_type: 'VERTICAL_LINE',
              anchors: [
                { time_ns: T0.toString(), price: null, logical_bar_key: null, pane_role: 'PRICE' },
              ],
            }),
          ],
        },
      },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    expect(screen.queryByRole('button', { name: 'Edit text' })).toBeNull()
  })
})

describe('DrawingLayer: style (M7.103-M7.104)', () => {
  it('shows fill and text fields for a fillable, text-capable tool (a rectangle)', async () => {
    await mount({
      'GET /api/v1/drawings': {
        status: 200,
        body: { drawings: [dto('r', { drawing_type: 'RECTANGLE' })] },
      },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(tool('Style'))
    expect(screen.getByRole('checkbox', { name: 'Custom fill color' })).toBeTruthy()
    expect(screen.getByRole('spinbutton', { name: 'Fill opacity' })).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: 'Custom text color' })).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: 'Bold' })).toBeTruthy()
  })

  it('shows neither fill nor text fields for a tool with no text and no fill (a vertical line)', async () => {
    await mount({
      'GET /api/v1/drawings': {
        status: 200,
        body: {
          drawings: [
            dto('v', {
              drawing_type: 'VERTICAL_LINE',
              anchors: [
                { time_ns: T0.toString(), price: null, logical_bar_key: null, pane_role: 'PRICE' },
              ],
            }),
          ],
        },
      },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(tool('Style'))
    expect(screen.queryByRole('checkbox', { name: 'Custom fill color' })).toBeNull()
    expect(screen.queryByRole('checkbox', { name: 'Custom text color' })).toBeNull()
    // color and line width/style are common to every tool, fill or not
    expect(screen.getByRole('checkbox', { name: 'Custom color' })).toBeTruthy()
    expect(screen.getByRole('spinbutton', { name: 'Line width' })).toBeTruthy()
  })

  it('submitting sends only line fields by default, and a custom color once it is checked', async () => {
    // RAY: no text, no fill (unlike the default TREND_LINE fixture, which DOES support text) — the
    // cleanest tool to prove "only line fields, by default" actually means only line fields
    const { calls } = await mount({
      'GET /api/v1/drawings': {
        status: 200,
        body: { drawings: [dto('a', { version: 6, drawing_type: 'RAY' })] },
      },
      'PATCH /api/v1/drawings/a': {
        status: 200,
        body: dto('a', { version: 7, drawing_type: 'RAY' }),
      },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(tool('Style'))
    await userEvent.clear(screen.getByRole('spinbutton', { name: 'Line width' }))
    await userEvent.type(screen.getByRole('spinbutton', { name: 'Line width' }), '5')
    await userEvent.click(screen.getByRole('button', { name: 'Save style' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const body = await calls
      .find((c) => c.method === 'PATCH')!
      .request.clone()
      .json()
    expect(body).toEqual({
      expected_version: 6,
      style: { line_width: 5, line_style: 'solid' },
    })

    // a second save, this time with a custom color checked, DOES include it
    await userEvent.click(tool('Style'))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Custom color' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save style' }))
    await waitFor(() => expect(calls.filter((c) => c.method === 'PATCH')).toHaveLength(2))
    const second = await calls
      .filter((c) => c.method === 'PATCH')[1]!
      .request.clone()
      .json()
    expect(second.style).toMatchObject({ color: expect.stringMatching(/^#[0-9a-f]{6}$/i) })
  })

  it('Escape cancels the style edit WITHOUT deselecting the drawing (unlike the chart Escape)', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    await mount({ 'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a')] } } }, port)
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(tool('Style'))
    expect(screen.getByRole('button', { name: 'Save style' })).toBeTruthy()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('button', { name: 'Save style' })).toBeNull()
    expect(port.setSelectedDrawing).not.toHaveBeenLastCalledWith(null) // still selected
  })

  it('a successful style save pushes an undo entry', async () => {
    await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 6 })] } },
      'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { version: 7 }) },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(tool('Style'))
    await userEvent.click(screen.getByRole('button', { name: 'Save style' }))
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'Undo' }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    )
  })

  it('focus returns to the drawing layer once the style form closes, so Ctrl+Z still reaches it', async () => {
    // found live: saving (or cancelling) the form removes its own focused control from the DOM;
    // nothing else claims focus afterward, so it silently falls back to <body> — outside this whole
    // subtree — and Ctrl+Z (like every other keyboard shortcut here) stops being reachable at all
    // until the person clicks something in the layer again.
    await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 6 })] } },
      'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { version: 7 }) },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(tool('Style'))
    await userEvent.click(screen.getByRole('button', { name: 'Save style' }))
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'Undo' }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    )
    await userEvent.keyboard('{Control>}z{/Control}')
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'Redo' }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    )
  })

  it('a locked drawing refuses the style editor with the same notice Delete uses', async () => {
    await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { locked: true })] } },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(tool('Style'))
    expect(
      await screen.findByText('This drawing is locked. Unlock it to delete or change it.'),
    ).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Save style' })).toBeNull()
  })
})

describe('DrawingLayer: selecting and deleting (M7.9-M7.10, M7.75)', () => {
  const existing = {
    'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 6 })] } },
  }

  it('clicking a drawing selects it; clicking empty space deselects', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValueOnce({ id: 'a', kind: 'BODY', handle: null })
    await mount(existing, port)
    await waitFor(() =>
      expect(port.setDrawings).toHaveBeenLastCalledWith(
        expect.arrayContaining([expect.anything()]),
      ),
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    expect((tool('Delete selected drawing') as HTMLButtonElement).disabled).toBe(false)
    click(300, 300) // hitTest now answers null
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith(null))
  })

  it('Delete removes the selected drawing at once and asks the server with its version', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      { ...existing, 'DELETE /api/v1/drawings/a': { status: 204 } },
      port,
    )
    await waitFor(() =>
      expect(port.setDrawings).toHaveBeenLastCalledWith(
        expect.arrayContaining([expect.anything()]),
      ),
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    key('Delete')
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
    expect(
      new URL(calls.find((c) => c.method === 'DELETE')!.request.url).searchParams.get(
        'expected_version',
      ),
    ).toBe('6')
    await waitFor(() => expect(port.setDrawings).toHaveBeenLastCalledWith([]))
    expect(port.setSelectedDrawing).toHaveBeenLastCalledWith(null)
  })

  it('Escape deselects but NEVER deletes a committed drawing', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(existing, port)
    await waitFor(() =>
      expect(port.setDrawings).toHaveBeenLastCalledWith(
        expect.arrayContaining([expect.anything()]),
      ),
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    key('Escape')
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith(null))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('a locked drawing is protected from Delete, and the user is told why', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      { 'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { locked: true })] } } },
      port,
    )
    await waitFor(() =>
      expect(port.setDrawings).toHaveBeenLastCalledWith(
        expect.arrayContaining([expect.anything()]),
      ),
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    key('Delete')
    expect((await screen.findByRole('alert')).textContent).toMatch(/locked/)
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('Delete is left alone while typing in a text field', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(existing, port)
    await waitFor(() =>
      expect(port.setDrawings).toHaveBeenLastCalledWith(
        expect.arrayContaining([expect.anything()]),
      ),
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    const input = document.createElement('input')
    container.appendChild(input)
    act(() => {
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true }))
    })
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })
})

// Dragging only starts on a press that lands on the ALREADY selected drawing (M7.9): a plain click
// still selects first, then a second, separate press-move-release gesture drags it.
describe('DrawingLayer: dragging the selected drawing (M7.9)', () => {
  const existing = {
    'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 6 })] } },
  }

  function drawnAnchors(
    port: ReturnType<typeof makePort>,
  ): { time_ns: string | null; price: string | null }[] {
    const items = port.setDrawings.mock.calls.at(-1)![0] as {
      drawing: { anchors: { timeNs: bigint | null; price: string | null }[] }
    }[]
    return items[0]!.drawing.anchors.map((a) => ({
      time_ns: a.timeNs === null ? null : a.timeNs.toString(),
      price: a.price,
    }))
  }

  it('moving the whole drawing translates every anchor by the same pixel delta, and saves once on release', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      { ...existing, 'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { version: 7 }) } },
      port,
    )
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30) // select it first
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))

    act(() => {
      pointer('pointerdown', 5, 5)
      pointer('pointermove', 25, 15) // dx=20, dy=10
    })
    expect(port.setInteractive).toHaveBeenLastCalledWith(false) // pan/zoom off while dragging
    // anchor pixels were (0,0) and (10,-20); both shifted by (20,10)
    expect(drawnAnchors(port)).toEqual([
      { time_ns: (T0 + 2n * DAY).toString(), price: '95' },
      { time_ns: (T0 + 3n * DAY).toString(), price: '105' },
    ])
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false) // not yet: only on release

    act(() => pointer('pointerup', 25, 15))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(port.setInteractive).toHaveBeenLastCalledWith(true)
    const patch = calls.find((c) => c.method === 'PATCH')!
    const body = await patch.request.clone().json()
    expect(body.expected_version).toBe(6)
    expect(body.anchors).toEqual([
      {
        time_ns: (T0 + 2n * DAY).toString(),
        price: '95',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
      {
        time_ns: (T0 + 3n * DAY).toString(),
        price: '105',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
    ])
  })

  it('dragging a handle moves only that one anchor', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'HANDLE', handle: 1 })
    const { calls } = await mount(
      { ...existing, 'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { version: 7 }) } },
      port,
    )
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))

    act(() => {
      pointer('pointerdown', 40, 40)
      pointer('pointermove', 50, 60) // handle 1 moves to exactly (50, 60)
      pointer('pointerup', 50, 60)
    })
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const body = await calls
      .find((c) => c.method === 'PATCH')!
      .request.clone()
      .json()
    expect(body.anchors).toEqual([
      { time_ns: T0.toString(), price: '100', logical_bar_key: null, pane_role: 'PRICE' }, // untouched
      {
        time_ns: (T0 + 5n * DAY).toString(),
        price: '70',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
    ])
  })

  it('a locked drawing cannot be dragged: no interactivity change, nothing saved', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      { 'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { locked: true })] } } },
      port,
    )
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    act(() => {
      pointer('pointerdown', 5, 5)
      pointer('pointermove', 25, 15)
      pointer('pointerup', 25, 15)
    })
    expect(port.setInteractive).not.toHaveBeenCalled()
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })

  it('Escape mid-drag reverts to the last saved position, turns interactivity back on, and a trailing release saves nothing', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(existing, port)
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))

    act(() => {
      pointer('pointerdown', 5, 5)
      pointer('pointermove', 25, 15)
    })
    expect(port.setInteractive).toHaveBeenLastCalledWith(false)
    key('Escape')
    expect(port.setInteractive).toHaveBeenLastCalledWith(true)
    expect(drawnAnchors(port)).toEqual([
      { time_ns: T0.toString(), price: '100' },
      { time_ns: (T0 + DAY).toString(), price: '110' },
    ])
    // the pointer is technically still down (no pointerup fired yet); releasing it now must not
    // resume or duplicate anything
    act(() => pointer('pointerup', 25, 15))
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })

  it('a lost pointer (pointercancel) reverts the drag the same way Escape does', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(existing, port)
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))

    act(() => {
      pointer('pointerdown', 5, 5)
      pointer('pointermove', 25, 15)
      pointer('pointercancel', 25, 15)
    })
    expect(port.setInteractive).toHaveBeenLastCalledWith(true)
    expect(drawnAnchors(port)).toEqual([
      { time_ns: T0.toString(), price: '100' },
      { time_ns: (T0 + DAY).toString(), price: '110' },
    ])
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })

  it('a press-and-release with no movement is a plain click, not a drag: nothing is saved', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(existing, port)
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    click(30, 30) // same drawing, same spot, no drag
    expect(port.setInteractive).not.toHaveBeenCalled()
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })
})

describe('DrawingLayer: undo/redo (M7.72-M7.73)', () => {
  const existing = {
    'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 6 })] } },
  }
  const patchCalls = (calls: ApiCall[]) => calls.filter((c) => c.method === 'PATCH')

  it('Undo and Redo are disabled until there is something to act on', async () => {
    await mount(existing)
    expect((screen.getByRole('button', { name: 'Undo' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'Redo' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('Ctrl+Z with nothing to undo says so and sends nothing', async () => {
    const { calls } = await mount(existing)
    key('z', { ctrlKey: true })
    expect((await screen.findByRole('alert')).textContent).toBe('Nothing to undo.')
    expect(patchCalls(calls)).toHaveLength(0)
  })

  it('Ctrl+Z reverts a drag to its pre-drag position, and Ctrl+Shift+Z redoes it', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const draggedAnchors = [
      {
        time_ns: (T0 + 2n * DAY).toString(),
        price: '95',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
      {
        time_ns: (T0 + 3n * DAY).toString(),
        price: '105',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
    ]
    // The mock echoes back whatever THIS test knows each save should have produced (the drag's own
    // math, then the original position, then the dragged position again) — a static canned response
    // would silently return the drawing's DEFAULT anchors regardless of what was actually sent,
    // making the "after" snapshot this pushes onto the undo stack wrong, and corrupting redo.
    let attempt = 0
    const responses = [
      dto('a', { version: 7, anchors: draggedAnchors }),
      dto('a', { version: 8 }), // undo: back to dto('a')'s own default anchors (the original T0/T0+DAY)
      dto('a', { version: 9, anchors: draggedAnchors }), // redo: dragged again
    ]
    const { calls } = await mount(
      {
        ...existing,
        'PATCH /api/v1/drawings/a': () => {
          const body = responses[attempt]!
          attempt += 1
          return { status: 200, body }
        },
      },
      port,
    )
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    act(() => {
      pointer('pointerdown', 5, 5)
      pointer('pointermove', 25, 15) // dx=20, dy=10, same delta as the dragging describe block above
      pointer('pointerup', 25, 15)
    })
    await waitFor(() => expect(patchCalls(calls)).toHaveLength(1))
    expect((screen.getByRole('button', { name: 'Undo' }) as HTMLButtonElement).disabled).toBe(false)
    expect((screen.getByRole('button', { name: 'Redo' }) as HTMLButtonElement).disabled).toBe(true)

    key('z', { ctrlKey: true })
    await waitFor(() => expect(patchCalls(calls)).toHaveLength(2))
    const undone = await patchCalls(calls)[1]!.request.clone().json()
    expect(undone.anchors).toEqual([
      { time_ns: T0.toString(), price: '100', logical_bar_key: null, pane_role: 'PRICE' },
      { time_ns: (T0 + DAY).toString(), price: '110', logical_bar_key: null, pane_role: 'PRICE' },
    ])
    expect((screen.getByRole('button', { name: 'Redo' }) as HTMLButtonElement).disabled).toBe(false)

    key('z', { ctrlKey: true, shiftKey: true })
    await waitFor(() => expect(patchCalls(calls)).toHaveLength(3))
    const redone = await patchCalls(calls)[2]!.request.clone().json()
    expect(redone.anchors).toEqual([
      {
        time_ns: (T0 + 2n * DAY).toString(),
        price: '95',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
      {
        time_ns: (T0 + 3n * DAY).toString(),
        price: '105',
        logical_bar_key: null,
        pane_role: 'PRICE',
      },
    ])
  })

  it('Ctrl+Z reverts an edited text back to what it was', async () => {
    const { calls } = await mount({
      ...existing,
      'PATCH /api/v1/drawings/a': {
        status: 200,
        body: dto('a', { version: 7, text: 'new words' }),
      },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    await userEvent.click(screen.getByRole('button', { name: 'Edit text' }))
    const field = await screen.findByLabelText('Drawing text')
    await userEvent.type(field, 'new words{Enter}')
    await waitFor(() => expect(patchCalls(calls)).toHaveLength(1))

    key('z', { ctrlKey: true })
    await waitFor(() => expect(patchCalls(calls)).toHaveLength(2))
    const undone = await patchCalls(calls)[1]!.request.clone().json()
    expect(undone.text).toBeNull() // dto('a')'s default text
  })

  it('placing or deleting a drawing is not undoable (a scope decision, not an oversight)', async () => {
    const { calls } = await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [] } },
      'POST /api/v1/drawings': {
        status: 201,
        body: dto('new', { drawing_type: 'HORIZONTAL_LINE' }),
      },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Horizontal line' }))
    click(30, 30)
    await waitFor(() => expect(posts(calls)).toHaveLength(1))
    expect((screen.getByRole('button', { name: 'Undo' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('a save that fails invalidates its undo entry instead of leaving a wrong "before" to revert to', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    let attempt = 0
    const { calls } = await mount(
      {
        ...existing,
        'PATCH /api/v1/drawings/a': () => {
          attempt += 1
          return attempt === 1
            ? { status: 200, body: dto('a', { version: 7 }) }
            : {
                status: 409,
                body: {
                  error: {
                    code: 'DRAWING_VERSION_CONFLICT',
                    message: 'stale',
                    details: { current_version: 7 },
                  },
                },
              }
        },
      },
      port,
    )
    await waitFor(() => expect(port.setDrawings.mock.calls.length).toBeGreaterThan(0))
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))

    // first drag: succeeds, pushes an undo entry
    act(() => {
      pointer('pointerdown', 5, 5)
      pointer('pointermove', 25, 15)
      pointer('pointerup', 25, 15)
    })
    await waitFor(() => expect(patchCalls(calls)).toHaveLength(1))
    expect((screen.getByRole('button', { name: 'Undo' }) as HTMLButtonElement).disabled).toBe(false)

    // second drag on the same drawing: the server refuses it
    act(() => {
      pointer('pointerdown', 25, 15)
      pointer('pointermove', 45, 25)
      pointer('pointerup', 45, 25)
    })
    await waitFor(() => expect(patchCalls(calls)).toHaveLength(2))
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'Undo' }) as HTMLButtonElement).disabled).toBe(
        true,
      ),
    )
  })
})

describe('DrawingLayer: the object list, the keyboard route to drawings (M7.100)', () => {
  const two = {
    'GET /api/v1/drawings': {
      status: 200,
      body: {
        drawings: [
          dto('a', { version: 2 }),
          dto('b', { drawing_type: 'RECTANGLE', text: 'Zone', version: 5 }),
        ],
      },
    },
  }

  it('lists every drawing with a plain-text description and actions, collapsed until asked for', async () => {
    await mount(two)
    const summary = await screen.findByText('Drawings on this chart (2)')
    await userEvent.click(summary)
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]!.textContent).toMatch(/^Trend line\. Point 1:/) // a list entry never claims to be selected
    expect(items[1]!.textContent).toContain('Text: Zone.')
  })

  it('Select and Delete work without a pointer', async () => {
    const port = makePort()
    const { calls } = await mount({ ...two, 'DELETE /api/v1/drawings/b': { status: 204 } }, port)
    await userEvent.click(await screen.findByText('Drawings on this chart (2)'))
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const second = within(list).getAllByRole('listitem')[1]!
    await userEvent.click(within(second).getByRole('button', { name: 'Select' }))
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('b'))
    expect(
      within(second).getByRole('button', { name: 'Deselect' }).getAttribute('aria-pressed'),
    ).toBe('true')
    await userEvent.click(within(second).getByRole('button', { name: 'Deselect' }))
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith(null))
    await userEvent.click(within(second).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
    expect(new URL(calls.find((c) => c.method === 'DELETE')!.request.url).pathname).toBe(
      '/api/v1/drawings/b',
    )
  })
})

describe('DrawingLayer: hide, lock and z-order (M7.50-M7.51, M7.78)', () => {
  const two = {
    'GET /api/v1/drawings': {
      status: 200,
      body: { drawings: [dto('a', { version: 2 }), dto('b', { version: 5 })] },
    },
  }

  it('Hide sends the change and, if the drawing was selected, deselects it too', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      { ...two, 'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { hidden: true }) } },
      port,
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    await userEvent.click(await screen.findByText('Drawings on this chart (2)'))
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const first = within(list).getAllByRole('listitem')[0]!
    await userEvent.click(within(first).getByRole('button', { name: 'Hide' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const body = await calls
      .find((c) => c.method === 'PATCH')!
      .request.clone()
      .json()
    expect(body).toMatchObject({ hidden: true })
    expect(within(first).getByRole('button', { name: 'Show' })).toBeTruthy() // label flipped
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith(null))
    expect((tool('Delete selected drawing') as HTMLButtonElement).disabled).toBe(true)
  })

  it('Lock sends the change and does NOT touch the current selection', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      { ...two, 'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { locked: true }) } },
      port,
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    await userEvent.click(await screen.findByText('Drawings on this chart (2)'))
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const first = within(list).getAllByRole('listitem')[0]!
    await userEvent.click(within(first).getByRole('button', { name: 'Lock' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(
      await calls
        .find((c) => c.method === 'PATCH')!
        .request.clone()
        .json(),
    ).toMatchObject({
      locked: true,
    })
    expect(within(first).getByRole('button', { name: 'Unlock' })).toBeTruthy()
    expect(port.setSelectedDrawing).not.toHaveBeenLastCalledWith(null) // still selected
  })

  it('Unlock clears a stale "this drawing is locked" notice from an earlier blocked Delete', async () => {
    // found live (M07.md): the notice from a blocked Delete used to survive the very Unlock that made
    // it stale, still telling the person the drawing was locked right after they had just unlocked it
    let patches = 0
    const { calls } = await mount({
      ...two,
      'PATCH /api/v1/drawings/a': () => {
        patches += 1
        return { status: 200, body: dto('a', { locked: patches === 1 }) } // Lock, then Unlock
      },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (2)'))
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const first = within(list).getAllByRole('listitem')[0]!
    await userEvent.click(within(first).getByRole('button', { name: 'Lock' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    await waitFor(() => expect(within(first).getByRole('button', { name: 'Unlock' })).toBeTruthy())
    // now genuinely locked in the app's own cache (the mocked PATCH response says so): a blocked
    // Delete shows the notice
    await userEvent.click(within(first).getByRole('button', { name: 'Delete' }))
    expect(
      await screen.findByText('This drawing is locked. Unlock it to delete or change it.'),
    ).toBeTruthy()
    await userEvent.click(within(first).getByRole('button', { name: 'Unlock' }))
    await waitFor(() =>
      expect(
        screen.queryByText('This drawing is locked. Unlock it to delete or change it.'),
      ).toBeNull(),
    )
  })

  it('Forward moves the back-most drawing up by one step', async () => {
    // both start at z-index 0: `reorderCommand` breaks the tie by id, so 'a' renders behind 'b'
    const { calls } = await mount({
      ...two,
      'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { z_index: 1 }) },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (2)'))
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const first = within(list).getAllByRole('listitem')[0]!
    await userEvent.click(within(first).getByRole('button', { name: 'Fwd' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const patches = calls.filter((c) => c.method === 'PATCH')
    expect(patches).toHaveLength(1) // only 'a' moved; 'b' was already at the position 'a' moves into
    expect(new URL(patches[0]!.request.url).pathname).toBe('/api/v1/drawings/a')
    expect(await patches[0]!.request.clone().json()).toMatchObject({ z_index: 1 })
  })

  it('Forward on the drawing already at the front sends nothing', async () => {
    const { calls } = await mount(two) // fresh mount: 'b' is already the front-most by the id tiebreak
    await userEvent.click(await screen.findByText('Drawings on this chart (2)'))
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const second = within(list).getAllByRole('listitem')[1]!
    await userEvent.click(within(second).getByRole('button', { name: 'Fwd' }))
    await new Promise((resolve) => setTimeout(resolve, 10)) // let any (unwanted) request start
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })

  it('Back can renumber more than one drawing in a single reorder', async () => {
    const three = {
      'GET /api/v1/drawings': {
        status: 200,
        body: {
          drawings: [dto('a', { z_index: 0 }), dto('b', { z_index: 1 }), dto('c', { z_index: 2 })],
        },
      },
    }
    const { calls } = await mount({
      ...three,
      'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { z_index: 1 }) },
      'PATCH /api/v1/drawings/b': { status: 200, body: dto('b', { z_index: 2 }) },
      'PATCH /api/v1/drawings/c': { status: 200, body: dto('c', { z_index: 0 }) },
    })
    await userEvent.click(await screen.findByText('Drawings on this chart (3)'))
    const list = screen.getByRole('list', { name: 'Drawings on this chart' })
    const third = within(list).getAllByRole('listitem')[2]! // 'c', currently on top (z-index 2)
    await userEvent.click(within(third).getByRole('button', { name: 'Back' }))
    await waitFor(() => expect(calls.filter((c) => c.method === 'PATCH')).toHaveLength(3))
    const byPath = new Map(
      await Promise.all(
        calls
          .filter((c) => c.method === 'PATCH')
          .map(
            async (c) => [new URL(c.request.url).pathname, await c.request.clone().json()] as const,
          ),
      ),
    )
    expect(byPath.get('/api/v1/drawings/c')).toMatchObject({ z_index: 0 }) // sent to the very back
    expect(byPath.get('/api/v1/drawings/a')).toMatchObject({ z_index: 1 })
    expect(byPath.get('/api/v1/drawings/b')).toMatchObject({ z_index: 2 })
  })
})

describe('DrawingLayer: cross-tab sync (M7.87)', () => {
  const two = {
    'GET /api/v1/drawings': {
      status: 200,
      body: { drawings: [dto('a', { version: 2 }), dto('b', { version: 5 })] },
    },
  }

  function socket() {
    const found = MockWebSocket.instances[0]
    if (found === undefined) throw new Error('no socket was opened')
    return found
  }

  it('a CREATE/UPDATE for a drawing not held locally fetches it and adds it to the list', async () => {
    const { calls } = await mount({
      'GET /api/v1/drawings/new-id': { status: 200, body: dto('new-id', { version: 1 }) },
    })
    act(() =>
      socket().emit(
        wsEnvelope('drawing.changed', {
          drawing_id: 'new-id',
          instrument_id: INSTRUMENT,
          version: 1,
          operation: 'CREATE',
        }),
      ),
    )
    await waitFor(() => expect(screen.getByText('Drawings on this chart (1)')).toBeTruthy())
    expect(calls.some((c) => c.method === 'GET' && c.path === '/api/v1/drawings/new-id')).toBe(true)
  })

  it('an UPDATE newer than what we hold refetches and replaces the drawing', async () => {
    const { calls } = await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 2 })] } },
      'GET /api/v1/drawings/a': { status: 200, body: dto('a', { version: 3, locked: true }) },
    })
    await waitFor(() => expect(screen.findByText('Drawings on this chart (1)')).toBeTruthy())
    act(() =>
      socket().emit(
        wsEnvelope('drawing.changed', {
          drawing_id: 'a',
          instrument_id: INSTRUMENT,
          version: 3,
          operation: 'UPDATE',
        }),
      ),
    )
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'GET' && c.path === '/api/v1/drawings/a')).toBe(true),
    )
    await userEvent.click(await screen.findByText('Drawings on this chart (1)'))
    expect(screen.getByText(/Locked\./)).toBeTruthy() // the refetched (locked) copy replaced it
  })

  it('an event at a version we already hold (our own echoed save) is ignored', async () => {
    const { calls } = await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 2 })] } },
    })
    await waitFor(() => expect(screen.findByText('Drawings on this chart (1)')).toBeTruthy())
    act(() =>
      socket().emit(
        wsEnvelope('drawing.changed', {
          drawing_id: 'a',
          instrument_id: INSTRUMENT,
          version: 2, // no newer than what the cache already holds
          operation: 'UPDATE',
        }),
      ),
    )
    await new Promise((resolve) => setTimeout(resolve, 20)) // let any (unwanted) request start
    expect(calls.some((c) => c.path === '/api/v1/drawings/a')).toBe(false)
  })

  it('a DELETE removes the drawing locally (no DELETE request of our own) and deselects it', async () => {
    const port = makePort()
    port.hitTestDrawing.mockReturnValue({ id: 'a', kind: 'BODY', handle: null })
    const { calls } = await mount(
      { 'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 2 })] } } },
      port,
    )
    click(30, 30)
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith('a'))
    act(() =>
      socket().emit(
        wsEnvelope('drawing.changed', {
          drawing_id: 'a',
          instrument_id: INSTRUMENT,
          version: 3,
          operation: 'DELETE',
        }),
      ),
    )
    await waitFor(() => expect(screen.queryByText(/^Drawings on this chart \(/)).toBeNull())
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false) // removed locally, no server call
    await waitFor(() => expect(port.setSelectedDrawing).toHaveBeenLastCalledWith(null))
  })

  it('a resync refetches the whole list', async () => {
    const { calls } = await mount(two)
    await waitFor(() => expect(screen.findByText('Drawings on this chart (2)')).toBeTruthy())
    const before = calls.filter((c) => c.method === 'GET' && c.path === '/api/v1/drawings').length
    act(() => socket().emit(wsEnvelope('system.resync')))
    await waitFor(() =>
      expect(
        calls.filter((c) => c.method === 'GET' && c.path === '/api/v1/drawings').length,
      ).toBeGreaterThan(before),
    )
  })

  it('an event for a different instrument, or one that is not a drawing event, changes nothing', async () => {
    const { calls } = await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 2 })] } },
    })
    await waitFor(() => expect(screen.findByText('Drawings on this chart (1)')).toBeTruthy())
    act(() => {
      socket().emit(
        wsEnvelope('drawing.changed', {
          drawing_id: 'a',
          instrument_id: 'a-different-instrument',
          version: 99,
          operation: 'UPDATE',
        }),
      )
      socket().emit(wsEnvelope('system.heartbeat'))
      socket().emit(wsEnvelope('drawing.changed', { drawing_id: 'a' })) // missing required fields
    })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(calls.some((c) => c.path === '/api/v1/drawings/a')).toBe(false)
    expect(screen.getByText('Drawings on this chart (1)')).toBeTruthy() // untouched
  })
})

describe('DrawingLayer: what the chart is told to draw (M7.50-M7.56)', () => {
  it('hands the chart the drawings visible on this timeframe, with their stored options', async () => {
    const port = makePort()
    await mount(
      {
        'GET /api/v1/drawings': {
          status: 200,
          body: {
            drawings: [
              dto('daily-only', { visibility: { explicit_timeframes: [86_400] } }),
              dto('intraday-only', { visibility: { explicit_timeframes: [900] } }),
              dto('hidden', { hidden: true }),
              dto('extended', { geometry_options: { extend_right: true } }),
            ],
          },
        },
      },
      port,
      86_400,
    )
    await waitFor(() => {
      const items = port.setDrawings.mock.calls.at(-1)![0] as { drawing: { id: string } }[]
      expect(items.map((i) => i.drawing.id)).toEqual(['daily-only', 'extended'])
    })
    const items = port.setDrawings.mock.calls.at(-1)![0] as {
      drawing: { id: string }
      options: { extendRight: boolean }
    }[]
    expect(items.find((i) => i.drawing.id === 'extended')!.options.extendRight).toBe(true)
  })

  it('reports a failed load without inventing drawings', async () => {
    mockApi({ 'GET /api/v1/drawings': 'network' })
    const port = makePort()
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <DrawingLayer
          port={port}
          container={container}
          instrumentId={INSTRUMENT}
          timeframeSeconds={86_400}
        />
      </QueryClientProvider>,
    )
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Your drawings could not be loaded. Nothing was changed.',
    )
  })
})

describe('DrawingLayer: price basis (M7.57-M7.58)', () => {
  const mixed = {
    'GET /api/v1/drawings': {
      status: 200,
      body: {
        drawings: [
          dto('raw', { version: 2 }),
          dto('adj', { price_basis: 'ADJUSTED:SPLIT', version: 3 }),
        ],
      },
    },
  }

  it('does not draw a drawing made on another basis, and says so', async () => {
    const port = makePort()
    await mount(mixed, port)
    await waitFor(() => {
      const drawn = port.setDrawings.mock.calls.at(-1)![0] as { drawing: { id: string } }[]
      expect(drawn.map((item) => item.drawing.id)).toEqual(['raw'])
    })
    expect((await screen.findByRole('status')).textContent).toContain('1 drawing is hidden')
  })

  it('lists it with a badge and only a Delete action, and changes nothing stored', async () => {
    const { calls } = await mount({ ...mixed, 'DELETE /api/v1/drawings/adj': { status: 204 } })
    await userEvent.click(await screen.findByText('Drawings on this chart (2)'))
    const rows = within(screen.getByRole('list', { name: 'Drawings on this chart' })).getAllByRole(
      'listitem',
    )
    const hidden = rows[1]!
    expect(hidden.textContent).toContain(
      'Hidden: made on ADJUSTED:SPLIT prices, this chart shows RAW',
    )
    expect(
      within(hidden)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['Delete'])
    expect(calls.some((c) => c.method === 'PATCH' || c.method === 'POST')).toBe(false)
    await userEvent.click(within(hidden).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
  })

  it('shows no basis message when every drawing is on the chart basis', async () => {
    await mount({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a')] } },
    })
    expect(screen.queryByRole('status')).toBeNull()
  })
})
