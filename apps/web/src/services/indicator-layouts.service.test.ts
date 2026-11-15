import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, mockApi, type MockResponder } from '../test/mock-api'
import { fetchMock } from '../test/setup'
import { useIndicatorLayout } from './indicator-layouts.service'

const EMPTY: MockResponder = { status: 200, body: { layouts: [] } }

function layout(
  id: string,
  version: number,
  instances: {
    instance_id: string
    indicator_id: string
    parameters?: object
    style?: object
  }[] = [],
  isDefault = true,
) {
  return {
    layout_id: id,
    name: 'Default Analysis',
    is_default: isDefault,
    version,
    instances: instances.map((i) => ({
      instance_id: i.instance_id,
      indicator_id: i.indicator_id,
      parameters: i.parameters ?? {},
      style: i.style ?? {},
      pane_order: 0,
      visible: true,
      collapsed: false,
    })),
  }
}

describe('useIndicatorLayout (M6.191-M6.199)', () => {
  it('loads the existing default layout', async () => {
    mockApi({
      'GET /api/v1/chart-indicator-layouts': {
        status: 200,
        body: { layouts: [layout('L1', 3, [{ instance_id: 'i1', indicator_id: 'ema' }])] },
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    expect(result.current.state).toMatchObject({
      layoutId: 'L1',
      version: 3,
      instances: [{ instanceId: 'i1', indicatorId: 'ema' }],
    })
  })

  it('a first-time user has no layout row yet, and nothing is created until they add something', async () => {
    mockApi({ 'GET /api/v1/chart-indicator-layouts': EMPTY })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    expect(result.current.state).toMatchObject({ layoutId: '', instances: [] })
  })

  it('adding the first indicator creates an EMPTY-named default layout, never pre-filled', async () => {
    const created = layout('L2', 1)
    const withEma = layout('L2', 2, [
      { instance_id: 'i1', indicator_id: 'ema', parameters: { length: 20 } },
    ])
    const calls = mockApi({
      'GET /api/v1/chart-indicator-layouts': EMPTY,
      'POST /api/v1/chart-indicator-layouts': { status: 201, body: created },
      'POST /api/v1/chart-indicator-layouts/L2/instances': { status: 201, body: withEma },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.add('ema', { length: 20 }))
    await waitFor(() =>
      expect(result.current.state).toMatchObject({
        layoutId: 'L2',
        version: 2,
        instances: [{ indicatorId: 'ema' }],
      }),
    )
    const createCall = calls.find(
      (c) => c.method === 'POST' && c.path === '/api/v1/chart-indicator-layouts',
    )!
    const createBody = await createCall.request.clone().json()
    expect(createBody).toMatchObject({ is_default: true })
    expect(createBody.name).not.toMatch(/rsi|macd/i)
    const addCall = calls.find((c) => c.path === '/api/v1/chart-indicator-layouts/L2/instances')!
    expect(await addCall.request.clone().json()).toMatchObject({
      expected_version: 1,
      indicator_id: 'ema',
    })
  })

  it('two rapid adds from a fresh (no-layout) state create only one layout and both land', async () => {
    // This fake server does not itself enforce `expected_version` (a synchronous mock responder
    // cannot read a Request body); what proves the client serializes its writes is the ASSERTIONS
    // below — a single create call, and the second add's own `expected_version` equal to what the
    // first add's response actually returned, never the stale value both adds started with.
    let created: string | null = null
    let version = 0
    let instances: { instance_id: string; indicator_id: string; parameters: object }[] = []
    let createCalls = 0
    let nextInstance = 1
    const calls = mockApi({
      'GET /api/v1/chart-indicator-layouts': () => ({
        status: 200,
        body: { layouts: created === null ? [] : [layout(created, version, instances)] },
      }),
      'POST /api/v1/chart-indicator-layouts': () => {
        createCalls += 1
        created = 'L9'
        version = 1
        return { status: 201, body: layout(created, version, instances) }
      },
      'POST /api/v1/chart-indicator-layouts/L9/instances': () => {
        version += 1
        instances = [
          ...instances,
          { instance_id: `i${nextInstance}`, indicator_id: `ind${nextInstance}`, parameters: {} },
        ]
        nextInstance += 1
        return { status: 201, body: layout(created!, version, instances) }
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => {
      result.current.add('ema', {})
      result.current.add('rsi', {})
    })
    await waitFor(() =>
      expect(result.current.state).toMatchObject({
        layoutId: 'L9',
        version: 3,
        instances: [{}, {}],
      }),
    )
    expect(createCalls).toBe(1) // never two competing default layouts
    const addCalls = calls.filter((c) => c.path === '/api/v1/chart-indicator-layouts/L9/instances')
    expect(addCalls).toHaveLength(2)
    const bodies = await Promise.all(addCalls.map((c) => c.request.clone().json()))
    expect(bodies.map((b) => b.expected_version)).toEqual([1, 2]) // the second waited for the first
    expect(result.current.conflictNote).toBeNull() // no spurious "changed elsewhere" from our own adds
  })

  it('removing sends the current version and applies the server answer', async () => {
    mockApi({
      'GET /api/v1/chart-indicator-layouts': {
        status: 200,
        body: { layouts: [layout('L1', 5, [{ instance_id: 'i1', indicator_id: 'ema' }])] },
      },
      'DELETE /api/v1/chart-indicator-layouts/L1/instances/i1': {
        status: 200,
        body: layout('L1', 6, []),
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.remove('i1'))
    await waitFor(() => expect(result.current.state).toMatchObject({ version: 6, instances: [] }))
  })

  it('updating sends the new parameters and the current version, and applies the result', async () => {
    const calls = mockApi({
      'GET /api/v1/chart-indicator-layouts': {
        status: 200,
        body: {
          layouts: [
            layout('L1', 4, [
              { instance_id: 'i1', indicator_id: 'ema', parameters: { length: 20 } },
            ]),
          ],
        },
      },
      'PATCH /api/v1/chart-indicator-layouts/L1/instances/i1': {
        status: 200,
        body: layout('L1', 5, [
          { instance_id: 'i1', indicator_id: 'ema', parameters: { length: 50 } },
        ]),
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.update('i1', { length: 50 }))
    await waitFor(() =>
      expect(result.current.state).toMatchObject({
        version: 5,
        instances: [{ instanceId: 'i1', parameters: { length: 50 } }],
      }),
    )
    const patchCall = calls.find((c) => c.method === 'PATCH')!
    expect(await patchCall.request.clone().json()).toEqual({
      expected_version: 4,
      parameters: { length: 50 },
    })
  })

  it('updating on an empty (never-created) layout is a no-op, not a crash', async () => {
    mockApi({ 'GET /api/v1/chart-indicator-layouts': EMPTY })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.update('i1', { length: 50 }))
    expect(result.current.state).toMatchObject({ layoutId: '', instances: [] })
  })

  it('hiding sends only visible and the current version, never parameters (M6.199)', async () => {
    const calls = mockApi({
      'GET /api/v1/chart-indicator-layouts': {
        status: 200,
        body: {
          layouts: [
            layout('L1', 4, [
              { instance_id: 'i1', indicator_id: 'ema', parameters: { length: 20 } },
            ]),
          ],
        },
      },
      'PATCH /api/v1/chart-indicator-layouts/L1/instances/i1': {
        status: 200,
        body: layout('L1', 5, [
          { instance_id: 'i1', indicator_id: 'ema', parameters: { length: 20 } },
        ]),
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.toggleVisible('i1', false))
    await waitFor(() => expect(result.current.state).toMatchObject({ version: 5 }))
    const patchCall = calls.find((c) => c.method === 'PATCH')!
    expect(await patchCall.request.clone().json()).toEqual({
      expected_version: 4,
      visible: false,
    })
  })

  it('toggling visibility on an empty (never-created) layout is a no-op, not a crash', async () => {
    mockApi({ 'GET /api/v1/chart-indicator-layouts': EMPTY })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.toggleVisible('i1', false))
    expect(result.current.state).toMatchObject({ layoutId: '', instances: [] })
  })

  it('a style edit sends only the WHOLE style object and the current version, never parameters (M6.172, M6.199)', async () => {
    const calls = mockApi({
      'GET /api/v1/chart-indicator-layouts': {
        status: 200,
        body: {
          layouts: [
            layout('L1', 7, [
              { instance_id: 'i1', indicator_id: 'ema', style: { color: '#ff0000' } },
            ]),
          ],
        },
      },
      'PATCH /api/v1/chart-indicator-layouts/L1/instances/i1': {
        status: 200,
        body: layout('L1', 8, [
          { instance_id: 'i1', indicator_id: 'ema', style: { color: '#ff0000', line_width: 3 } },
        ]),
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    // the caller is responsible for merging: it sends the full desired style, not a partial patch
    act(() => result.current.updateStyle('i1', { color: '#ff0000', line_width: 3 }))
    await waitFor(() =>
      expect(result.current.state).toMatchObject({
        version: 8,
        instances: [{ style: { color: '#ff0000', line_width: 3 } }],
      }),
    )
    const patchCall = calls.find((c) => c.method === 'PATCH')!
    expect(await patchCall.request.clone().json()).toEqual({
      expected_version: 7,
      style: { color: '#ff0000', line_width: 3 },
    })
  })

  it('a style edit on an empty (never-created) layout is a no-op, not a crash', async () => {
    mockApi({ 'GET /api/v1/chart-indicator-layouts': EMPTY })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.updateStyle('i1', { color: '#ff0000' }))
    expect(result.current.state).toMatchObject({ layoutId: '', instances: [] })
  })

  it('reordering sends the new id order and the current version (M6.190)', async () => {
    const calls = mockApi({
      'GET /api/v1/chart-indicator-layouts': {
        status: 200,
        body: {
          layouts: [
            layout('L1', 4, [
              { instance_id: 'i1', indicator_id: 'ema' },
              { instance_id: 'i2', indicator_id: 'rsi' },
            ]),
          ],
        },
      },
      'POST /api/v1/chart-indicator-layouts/L1/reorder': {
        status: 200,
        body: layout('L1', 5, [
          { instance_id: 'i2', indicator_id: 'rsi' },
          { instance_id: 'i1', indicator_id: 'ema' },
        ]),
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.reorder(['i2', 'i1']))
    await waitFor(() =>
      expect(result.current.state).toMatchObject({
        version: 5,
        instances: [{ instanceId: 'i2' }, { instanceId: 'i1' }],
      }),
    )
    const reorderCall = calls.find((c) => c.path === '/api/v1/chart-indicator-layouts/L1/reorder')!
    expect(await reorderCall.request.clone().json()).toEqual({
      expected_version: 4,
      instance_ids: ['i2', 'i1'],
    })
  })

  it('reordering on an empty (never-created) layout is a no-op, not a crash', async () => {
    mockApi({ 'GET /api/v1/chart-indicator-layouts': EMPTY })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.reorder(['i1', 'i2']))
    expect(result.current.state).toMatchObject({ layoutId: '', instances: [] })
  })

  it('a version conflict refetches instead of silently overwriting the remote change', async () => {
    let attempt = 0
    mockApi({
      'GET /api/v1/chart-indicator-layouts': () => {
        attempt += 1
        return attempt === 1
          ? { status: 200, body: { layouts: [layout('L1', 1, [])] } }
          : {
              status: 200,
              // the version and contents another tab left behind
              body: { layouts: [layout('L1', 2, [{ instance_id: 'other', indicator_id: 'rsi' }])] },
            }
      },
      'POST /api/v1/chart-indicator-layouts/L1/instances': {
        status: 409,
        body: { error: { code: 'CHART_LAYOUT_VERSION_CONFLICT', message: 'stale' } },
      },
    })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
    act(() => result.current.add('ema', {}))
    await waitFor(() => expect(result.current.conflictNote).not.toBeNull())
    await waitFor(() =>
      expect(result.current.state).toMatchObject({
        version: 2,
        instances: [{ indicatorId: 'rsi' }],
      }),
    )
  })

  it('reaches READY under Strict Mode’s double effect invocation (mount, cleanup, mount)', async () => {
    // Dev-mode Strict Mode runs (effect, cleanup, effect) once around the initial commit to
    // surface exactly this class of bug: a `mounted` ref cleared by the spurious first cleanup
    // and never set back to true would leave every subsequent `setState` silently skipped, so
    // the hook would stay LOADING forever even though the real request already succeeded.
    mockApi({ 'GET /api/v1/chart-indicator-layouts': { status: 200, body: { layouts: [] } } })
    const { result } = renderHook(() => useIndicatorLayout(), { reactStrictMode: true })
    await waitFor(() => expect(result.current.state.kind).toBe('READY'))
  })

  it('falls back to UNAVAILABLE (not stuck loading) when the server cannot be reached', async () => {
    mockApi({ 'GET /api/v1/chart-indicator-layouts': 'network' })
    const { result } = renderHook(() => useIndicatorLayout())
    await waitFor(() => expect(result.current.state.kind).toBe('UNAVAILABLE'))
    // add/remove on an unavailable layout are no-ops, never a crash
    act(() => result.current.add('ema', {}))
    act(() => result.current.remove('i1'))
    expect(result.current.state.kind).toBe('UNAVAILABLE')
  })

  it('unmounting mid-request does not update state after (no act warning, no crash)', async () => {
    let resolveGet: (value: Response) => void = () => undefined
    fetchMock.mockImplementation(
      () =>
        new Promise<Response>((resolve) => {
          resolveGet = resolve
        }),
    )
    const { unmount } = renderHook(() => useIndicatorLayout())
    unmount()
    resolveGet(json(200, { layouts: [] }))
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
})
