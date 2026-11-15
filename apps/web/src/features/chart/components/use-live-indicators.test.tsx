import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  IndicatorListener,
  IndicatorUpdate,
  LiveIndicatorRequest,
} from '../../../api/market-socket'
import type { IndicatorCalculation } from '../../../services/indicators.service'
import { useLiveIndicators, type LiveIndicatorsOptions } from './use-live-indicators'

const h = vi.hoisted(() => ({
  subscriptions: [] as { request: LiveIndicatorRequest; listener: IndicatorListener }[],
  released: [] as string[],
}))

vi.mock('../../../api/use-market-socket', () => ({
  getMarketSocket: () => ({
    subscribeIndicators: (request: LiveIndicatorRequest, listener: IndicatorListener) => {
      h.subscriptions.push({ request, listener })
      return () => h.released.push(request.chartId)
    },
  }),
}))

const KEY = ['indicators', 'calculate', { instrumentId: 'i1' }] as const
const EMA = { instance_id: 'e1', indicator_id: 'ema', parameters: { length: 20 } }

function options(over: Partial<LiveIndicatorsOptions> = {}): LiveIndicatorsOptions {
  return {
    enabled: true,
    instrumentId: 'i1',
    timeframe: '1m',
    sessionPolicy: 'REGULAR_ONLY',
    instances: [EMA],
    calculationKey: KEY,
    ...over,
  }
}

function calculation(): IndicatorCalculation {
  return {
    series: [
      {
        instance_id: 'e1',
        indicator_id: 'ema',
        points: [
          {
            time_ns: '10',
            values: { value: 1 },
            state: 'FINAL',
            gap_taint: false,
            contains_provisional_bar: false,
            contains_revised_bar: false,
            input_revision: 0,
          },
        ],
        error: null,
      },
    ],
  } as unknown as IndicatorCalculation
}

function update(time: string, value: number): IndicatorUpdate {
  return {
    type: 'indicator_update',
    chart_id: 'c',
    instance_id: 'e1',
    indicator_id: 'ema',
    time_ns: time,
    calculation_revision: 1,
    bar_revision: 0,
    values: { value },
    warmup: false,
    state: 'FINAL',
  }
}

let client: QueryClient
function setup(initial: LiveIndicatorsOptions) {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(KEY, calculation())
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return renderHook((props: LiveIndicatorsOptions) => useLiveIndicators(props), {
    wrapper,
    initialProps: initial,
  })
}

const held = () => client.getQueryData<IndicatorCalculation>(KEY)!.series[0]!.points
const current = () => h.subscriptions.at(-1)!

beforeEach(() => {
  h.subscriptions.length = 0
  h.released.length = 0
})

describe('useLiveIndicators', () => {
  it('subscribes the chart with exactly the instances it was given', () => {
    setup(options())
    expect(h.subscriptions).toHaveLength(1)
    expect(current().request).toMatchObject({
      instrumentId: 'i1',
      timeframe: '1m',
      sessionPolicy: 'REGULAR_ONLY',
      instances: [EMA],
    })
    expect(current().request.chartId).toBeTruthy()
  })

  it('subscribes nothing while disabled or with no instance, and releases when it becomes so', () => {
    const disabled = setup(options({ enabled: false }))
    expect(h.subscriptions).toHaveLength(0)
    disabled.unmount()
    const none = setup(options({ instances: [] }))
    expect(h.subscriptions).toHaveLength(0)
    none.unmount()

    const hook = setup(options())
    hook.rerender(options({ enabled: false }))
    expect(h.released).toHaveLength(1)
    expect(h.subscriptions).toHaveLength(1)
  })

  it('puts an update into the calculation the chart holds', () => {
    setup(options())
    act(() => current().listener(update('20', 5)))
    expect(held().map((p) => p.time_ns)).toEqual(['10', '20'])
    expect(held()[1]!.values).toEqual({ value: 5 })
    act(() => current().listener(update('20', 6))) // the same bar revised
    expect(held()).toHaveLength(2)
    expect(held()[1]!.values).toEqual({ value: 6 })
  })

  it('does not invent a calculation when none has been fetched yet', () => {
    setup(options({ calculationKey: ['indicators', 'calculate', 'other'] }))
    act(() => current().listener(update('20', 5)))
    expect(client.getQueryData(['indicators', 'calculate', 'other'])).toBeUndefined()
  })

  it('fetches again when an older bar changed or the socket was away', () => {
    setup(options())
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    act(() =>
      current().listener({
        type: 'indicator_invalidate',
        chart_id: 'c',
        instance_id: 'e1',
        from_time_ns: '5',
      }),
    )
    expect(invalidate).toHaveBeenCalledTimes(1)
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['indicators', 'calculate'] })
    act(() => current().listener({ type: 'indicator_reconnected' }))
    expect(invalidate).toHaveBeenCalledTimes(2)
    expect(h.subscriptions).toHaveLength(1) // the socket re-sent the subscription itself
  })

  it('after a resync fetches again AND subscribes again, because the server dropped its state', () => {
    setup(options())
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    act(() =>
      current().listener({
        type: 'indicator_resync',
        chart_id: 'c',
        instance_id: 'e1',
        reason: 'BUILD_CHANGED',
      }),
    )
    expect(invalidate).toHaveBeenCalledTimes(1)
    expect(h.released).toHaveLength(1)
    expect(h.subscriptions).toHaveLength(2)
  })

  it('says which instances the server would not run, and forgets them when it is released', () => {
    const hook = setup(options())
    act(() =>
      current().listener({
        type: 'indicator_subscription_ack',
        chart_id: 'c',
        accepted: [],
        rejected: [{ instance_id: 'e1', reason: 'SESSION_ANCHORS_NOT_AVAILABLE' }],
      }),
    )
    expect(hook.result.current.notLive).toEqual([
      { instanceId: 'e1', reason: 'SESSION_ANCHORS_NOT_AVAILABLE' },
    ])
    hook.rerender(options({ enabled: false }))
    expect(hook.result.current.notLive).toEqual([])
  })

  it('subscribes again when the instrument, timeframe or instances change, not on every render', () => {
    const hook = setup(options())
    hook.rerender(options()) // same values, new objects
    expect(h.subscriptions).toHaveLength(1)
    hook.rerender(options({ timeframe: '5m' }))
    expect(h.subscriptions).toHaveLength(2)
    expect(h.released).toHaveLength(1)
    hook.rerender(options({ timeframe: '5m', instances: [{ ...EMA, parameters: { length: 50 } }] }))
    expect(h.subscriptions).toHaveLength(3)
    hook.rerender(options({ timeframe: '5m', instrumentId: 'i2', instances: [EMA] }))
    expect(h.subscriptions).toHaveLength(4)
    hook.rerender(
      options({
        timeframe: '5m',
        instrumentId: 'i2',
        instances: [EMA],
        sessionPolicy: 'CONTINUOUS',
      }),
    )
    expect(h.subscriptions).toHaveLength(5)
    expect(current().request.sessionPolicy).toBe('CONTINUOUS')
  })

  it('releases on unmount', () => {
    const hook = setup(options())
    hook.unmount()
    expect(h.released).toEqual([current().request.chartId])
  })
})
