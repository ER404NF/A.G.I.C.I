import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import type { CreateInput, PersistedDrawing } from '../features/drawings/drawing-mapper'
import { mockApi } from '../test/mock-api'
import { CHANGED_ELSEWHERE, SAVE_FAILED, useDrawings, withChanges } from './drawings.service'

const INSTRUMENT = '11111111-1111-4111-8111-111111111111'
const T0 = 1_700_000_000_000_000_000n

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
      { time_ns: (T0 + 5n).toString(), price: '110', logical_bar_key: null, pane_role: 'PRICE' },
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

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
}

const input: CreateInput = {
  instrumentId: INSTRUMENT,
  drawing: {
    tool: 'TREND_LINE',
    anchors: [
      { timeNs: T0, logicalBarKey: null, price: '100', paneRole: 'PRICE' },
      { timeNs: T0 + 5n, logicalBarKey: null, price: '110', paneRole: 'PRICE' },
    ],
    style: {},
    text: null,
    locked: false,
    hidden: false,
  },
  scope: 'GLOBAL_SYMBOL',
  layoutId: null,
  chartSlotId: null,
}

describe('useDrawings (M7.83-M7.89)', () => {
  it('loads the instrument’s drawings, mapping times to bigint and skipping tools it does not know', async () => {
    const calls = mockApi({
      'GET /api/v1/drawings': {
        status: 200,
        body: { drawings: [dto('a'), dto('newer', { drawing_type: 'HOLOGRAM' })] },
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    expect(result.current.drawings.map((d) => d.drawing.id)).toEqual(['a'])
    expect(result.current.drawings[0]!.drawing.anchors[0]!.timeNs).toBe(T0)
    expect(new URL(calls[0]!.request.url).searchParams.get('instrument_id')).toBe(INSTRUMENT)
  })

  it('requests one chart view and rejects drawings owned by another layout or chart', async () => {
    const calls = mockApi({
      'GET /api/v1/drawings': {
        status: 200,
        body: {
          drawings: [
            dto('global'),
            dto('layout', { scope: 'LAYOUT_SYMBOL', layout_id: 'layout-1' }),
            dto('other-layout', { scope: 'LAYOUT_SYMBOL', layout_id: 'layout-2' }),
            dto('chart', {
              scope: 'CHART',
              layout_id: 'layout-1',
              chart_slot_id: 'slot-1',
            }),
            dto('other-chart', {
              scope: 'CHART',
              layout_id: 'layout-1',
              chart_slot_id: 'slot-2',
            }),
            dto('other-instrument', {
              instrument_id: '22222222-2222-4222-8222-222222222222',
            }),
          ],
        },
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT, 'layout-1', 'slot-1'), {
      wrapper: wrapper(),
    })
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    expect(result.current.drawings.map((entry) => entry.drawing.id)).toEqual([
      'global',
      'layout',
      'chart',
    ])
    const params = new URL(calls[0]!.request.url).searchParams
    expect(params.get('instrument_id')).toBe(INSTRUMENT)
    expect(params.get('layout_id')).toBe('layout-1')
    expect(params.get('chart_slot_id')).toBe('slot-1')
  })

  it('create posts market coordinates only and adds the saved drawing to the list', async () => {
    const calls = mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [] } },
      'POST /api/v1/drawings': { status: 201, body: dto('new') },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      expect((await result.current.create(input))?.drawing.id).toBe('new')
    })
    expect(result.current.drawings.map((d) => d.drawing.id)).toEqual(['new'])
    const post = calls.find((c) => c.method === 'POST')!
    const body = await post.request.clone().json()
    expect(body).toMatchObject({
      instrument_id: INSTRUMENT,
      drawing_type: 'TREND_LINE',
      scope: 'GLOBAL_SYMBOL',
      price_basis: 'RAW',
    })
    expect(body.anchors[0]).toEqual({
      time_ns: T0.toString(), // a decimal STRING: it exceeds 2^53
      price: '100', // an exact decimal string, never a float
      logical_bar_key: null,
      pane_role: 'PRICE',
    })
    expect(JSON.stringify(body)).not.toMatch(/"x"|"y"|pixel/i) // nothing pixel-shaped is ever sent
  })

  it('a failed create reports it and leaves the list as the server has it', async () => {
    mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [] } },
      'POST /api/v1/drawings': {
        status: 422,
        body: { error: { code: 'VALIDATION_ERROR', message: 'bad anchor' } },
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      expect(await result.current.create(input)).toBeNull()
    })
    expect(result.current.message).toBe(SAVE_FAILED)
    expect(result.current.drawings).toEqual([])
    act(() => result.current.dismissMessage())
    expect(result.current.message).toBeNull()
  })

  it('update is shown at once, sends only the changed fields with the current version, then takes the server copy', async () => {
    const calls = mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 4 })] } },
      'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { version: 5, locked: true }) },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    let saved: PersistedDrawing | null | undefined
    await act(async () => {
      saved = await result.current.update('a', { locked: true })
    })
    expect(saved!.drawing).toMatchObject({ locked: true, version: 5 }) // the real saved copy, for undo
    expect(result.current.drawings[0]!.drawing).toMatchObject({ locked: true, version: 5 })
    const patch = calls.find((c) => c.method === 'PATCH')!
    expect(await patch.request.clone().json()).toEqual({ expected_version: 4, locked: true })
  })

  it('updates Fibonacci geometry options without mixing them into presentation style', async () => {
    const options = { levels: [{ ratio: '-0.5', visible: true }] }
    const calls = mockApi({
      'GET /api/v1/drawings': {
        status: 200,
        body: { drawings: [dto('a', { drawing_type: 'FIB_RETRACEMENT', version: 4 })] },
      },
      'PATCH /api/v1/drawings/a': {
        status: 200,
        body: dto('a', {
          drawing_type: 'FIB_RETRACEMENT',
          version: 5,
          geometry_options: options,
        }),
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      expect(await result.current.update('a', { geometryOptions: options })).not.toBeNull()
    })
    expect(result.current.drawings[0]!.geometryOptions).toEqual(options)
    expect(
      await calls
        .find((call) => call.method === 'PATCH')!
        .request.clone()
        .json(),
    ).toEqual({
      expected_version: 4,
      geometry_options: options,
    })
  })

  it('withChanges predicts the post-save version (M7.87): a cross-tab echo race, found live', () => {
    // M7.84's server always bumps the version by exactly 1 on a successful PATCH; the optimistic
    // write predicts that here — not waiting for the response to confirm it — which closes a real
    // race found LIVE: the server announces `drawing.changed` to this same tab's OWN socket as part
    // of the SAME request that saves a change, and that WS message can reach the browser before the
    // PATCH's own HTTP response does. Without this prediction, `decideSyncAction` would see that echo
    // as newer than what the cache still held and wrongly treat our own save as a remote change —
    // invalidating the undo entry the very same save was about to create (see the M07 evidence doc).
    // A pure, direct check of the value, not the hook: the race itself is real async-timing between
    // two independent I/O channels (a WS frame vs. an HTTP response body) that jsdom/`act()` do not
    // reproduce in the same relative order a real browser's network stack can — confirmed live
    // instead, 3 times, with the fix removed and restored each time (same evidence doc).
    const persisted: PersistedDrawing = {
      instrumentId: INSTRUMENT,
      scope: 'GLOBAL_SYMBOL',
      layoutId: null,
      chartSlotId: null,
      priceBasis: 'RAW',
      visibility: {
        minTimeframeSeconds: null,
        maxTimeframeSeconds: null,
        explicitTimeframes: null,
      },
      geometryOptions: {},
      drawing: {
        id: 'a',
        tool: 'TREND_LINE',
        anchors: [],
        style: {},
        locked: false,
        hidden: false,
        visibleTimeframes: null,
        zIndex: 0,
        text: null,
        version: 4,
      },
    }
    expect(withChanges(persisted, { locked: true }).drawing).toMatchObject({
      locked: true,
      version: 5, // 4 + 1, predicted before any request is even sent
    })
  })

  it('update moves anchors as exact strings and keeps everything else out of the body', async () => {
    const calls = mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a')] } },
      'PATCH /api/v1/drawings/a': { status: 200, body: dto('a', { version: 2 }) },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      await result.current.update('a', {
        anchors: [
          { timeNs: T0 + 1n, logicalBarKey: null, price: '101.5', paneRole: 'PRICE' },
          { timeNs: T0 + 6n, logicalBarKey: null, price: '111.25', paneRole: 'PRICE' },
        ],
      })
    })
    const body = await calls
      .find((c) => c.method === 'PATCH')!
      .request.clone()
      .json()
    expect(Object.keys(body).sort()).toEqual(['anchors', 'expected_version'])
    expect(body.anchors[1]).toMatchObject({ time_ns: (T0 + 6n).toString(), price: '111.25' })
  })

  it('a version conflict says so in words and reloads the server copy', async () => {
    let gets = 0
    mockApi({
      'GET /api/v1/drawings': () => {
        gets += 1
        return {
          status: 200,
          body: { drawings: [dto('a', { version: gets === 1 ? 1 : 7, locked: gets > 1 })] },
        }
      },
      'PATCH /api/v1/drawings/a': {
        status: 409,
        body: {
          error: {
            code: 'DRAWING_VERSION_CONFLICT',
            message: 'stale',
            details: { current_version: 7 },
          },
        },
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      expect(await result.current.update('a', { hidden: true })).toBeNull()
    })
    expect(result.current.message).toBe(CHANGED_ELSEWHERE)
    await waitFor(() => expect(result.current.drawings[0]!.drawing.version).toBe(7)) // rolled back to the server
    expect(result.current.drawings[0]!.drawing.hidden).toBe(false)
  })

  it('remove takes it off the list at once, sends the current version, and restores it if the server refuses', async () => {
    const calls = mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 3 })] } },
      'DELETE /api/v1/drawings/a': { status: 204 },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      expect(await result.current.remove('a')).toBe(true)
    })
    expect(result.current.drawings).toEqual([])
    const del = calls.find((c) => c.method === 'DELETE')!
    expect(new URL(del.request.url).searchParams.get('expected_version')).toBe('3')

    mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('b')] } },
      'DELETE /api/v1/drawings/b': {
        status: 500,
        body: { error: { code: 'INTERNAL_ERROR', message: 'x' } },
      },
    })
    const second = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(second.result.current.drawings).toHaveLength(1))
    await act(async () => {
      expect(await second.result.current.remove('b')).toBe(false)
    })
    await waitFor(() =>
      expect(second.result.current.drawings.map((d) => d.drawing.id)).toEqual(['b']),
    )
    expect(second.result.current.message).toBe(SAVE_FAILED)
  })

  it('acting on a drawing it does not have is a quiet no-op, not a request', async () => {
    const calls = mockApi({ 'GET /api/v1/drawings': { status: 200, body: { drawings: [] } } })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      expect(await result.current.update('ghost', { locked: true })).toBeNull()
      expect(await result.current.remove('ghost')).toBe(false)
    })
    expect(calls.filter((c) => c.method !== 'GET')).toHaveLength(0)
  })

  it('reports a failed load', async () => {
    mockApi({ 'GET /api/v1/drawings': 'network' })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.isError).toBe(true))
    expect(result.current.drawings).toEqual([])
  })
})

// M7.87: the three reactions `useDrawingInteraction`'s sync consumer calls — never a direct user
// action, so none of them report a failure in words.
describe('useDrawings: cross-tab sync reactions (M7.87)', () => {
  it('refetchOne inserts a drawing this tab never had', async () => {
    mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [] } },
      'GET /api/v1/drawings/new': { status: 200, body: dto('new') },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    await act(async () => {
      await result.current.refetchOne('new')
    })
    await waitFor(() => expect(result.current.drawings.map((d) => d.drawing.id)).toEqual(['new']))
  })

  it('refetchOne replaces an existing drawing with the server copy', async () => {
    mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a', { version: 2 })] } },
      'GET /api/v1/drawings/a': { status: 200, body: dto('a', { version: 3, locked: true }) },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      await result.current.refetchOne('a')
    })
    await waitFor(() =>
      expect(result.current.drawings[0]!.drawing).toMatchObject({ version: 3, locked: true }),
    )
  })

  it('propagates a global drawing but removes a drawing moved to another layout', async () => {
    mockApi({
      'GET /api/v1/drawings': {
        status: 200,
        body: {
          drawings: [dto('moving', { scope: 'LAYOUT_SYMBOL', layout_id: 'layout-1' })],
        },
      },
      'GET /api/v1/drawings/global': { status: 200, body: dto('global') },
      'GET /api/v1/drawings/moving': {
        status: 200,
        body: dto('moving', { scope: 'LAYOUT_SYMBOL', layout_id: 'layout-2', version: 2 }),
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT, 'layout-1'), {
      wrapper: wrapper(),
    })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      await result.current.refetchOne('global')
      await result.current.refetchOne('moving')
    })
    await waitFor(() =>
      expect(result.current.drawings.map((entry) => entry.drawing.id)).toEqual(['global']),
    )
  })

  it('refetchOne removes the drawing locally when the server no longer has it (a 404)', async () => {
    mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a')] } },
      'GET /api/v1/drawings/a': {
        status: 404,
        body: { error: { code: 'RESOURCE_NOT_FOUND', message: 'x' } },
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      await result.current.refetchOne('a')
    })
    await waitFor(() => expect(result.current.drawings).toEqual([]))
  })

  it('refetchOne leaves the list alone when the request fails outright (no 404, a real error)', async () => {
    mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a')] } },
      'GET /api/v1/drawings/a': 'network',
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    await act(async () => {
      await result.current.refetchOne('a') // best effort: does not throw, does not change the cache
    })
    expect(result.current.drawings.map((d) => d.drawing.id)).toEqual(['a'])
  })

  it('removeLocal drops a drawing from the cache without calling the server', async () => {
    const calls = mockApi({
      'GET /api/v1/drawings': { status: 200, body: { drawings: [dto('a')] } },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
    act(() => result.current.removeLocal('a'))
    await waitFor(() => expect(result.current.drawings).toEqual([]))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('refetchAll reloads the whole list from the server', async () => {
    let gets = 0
    mockApi({
      'GET /api/v1/drawings': () => {
        gets += 1
        return { status: 200, body: { drawings: gets === 1 ? [] : [dto('a')] } }
      },
    })
    const { result } = renderHook(() => useDrawings(INSTRUMENT), { wrapper: wrapper() })
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    expect(result.current.drawings).toEqual([])
    act(() => result.current.refetchAll())
    await waitFor(() => expect(result.current.drawings).toHaveLength(1))
  })
})
