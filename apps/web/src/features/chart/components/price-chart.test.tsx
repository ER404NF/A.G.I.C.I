import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode, useSyncExternalStore } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { MarketBarsResult } from '../../../services/market-data.service'
import { getAiChartContext, setAiChartContext } from '../../ai/chart-context'
import {
  clearChartPreferences,
  loadChartPreferencesRaw,
  saveChartPreferencesRaw,
} from '../../../lib/ui-preferences'

interface FakeInstance {
  instanceId: string
  indicatorId: string
  parameters: Record<string, unknown>
  visible: boolean
  style: Record<string, unknown>
}

const h = vi.hoisted(() => ({
  fetchMarketBars: vi.fn(),
  created: 0,
  removed: 0,
  setData: [] as unknown[][],
  addedSeries: [] as { kind: string; pane: number | undefined; options: Record<string, unknown> }[],
  removedSeries: 0,
  registry: null as unknown,
  calculation: { data: undefined, isFetching: false, isError: false } as {
    data: unknown
    isFetching: boolean
    isError: boolean
  },
  calcParams: [] as unknown[],
  calcLive: [] as boolean[],
  liveOptions: [] as Record<string, unknown>[],
  liveNotLive: [] as { instanceId: string; reason: string }[],
  layoutInstances: [] as FakeInstance[],
  layoutListeners: new Set<() => void>(),
  crosshair: [] as ((param: unknown) => void)[],
  chartElement: document.createElement('div'),
  chartEvents: undefined as unknown,
  markerSets: [] as unknown[][],
  rangeListeners: [] as ((range: { from: number; to: number }) => void)[],
  visibleRange: null as { from: number; to: number } | null,
  inRange: null as { barsBefore: number; barsAfter: number } | null,
  chartApplied: [] as Record<string, unknown>[],
  scaleApplied: [] as Record<string, unknown>[],
  timeScaleApplied: [] as Record<string, unknown>[],
  resets: 0,
  freshness: null as unknown,
  logicalRange: null as { from: number; to: number } | null,
  logicalSet: [] as { from: number; to: number }[],
  crosshairPositions: [] as unknown[][],
  crosshairCleared: 0,
  shots: 0,
  updates: [] as { kind: string; data: unknown; historical: unknown }[],
  subs: [] as { id: string; channel: string; deliver: (event: unknown) => void }[],
  released: [] as string[],
  socketState: { outcome: undefined, status: 'open' } as {
    outcome: unknown
    status: string
  },
  intradayDays: new Map<string, number | null>(),
  drawingViews: [] as Record<string, unknown>[],
}))

vi.mock('../../../services/events.service', () => ({
  useChartEvents: () => ({ data: h.chartEvents }),
  // the price-response sections are closed, so nothing is asked for
  useEventOutcomes: () => ({ isPending: true, isError: false, isSuccess: false }),
}))

vi.mock('../../../services/indicators.service', () => ({
  useIndicatorRegistry: () => ({ data: { indicators: h.registry } }),
  useIndicatorCalculation: (params: unknown, live: boolean) => {
    h.calcParams.push(params)
    h.calcLive.push(live)
    return h.calculation
  },
}))

// the socket side of live indicators has its own tests; here only what the chart ASKS for matters
vi.mock('./use-live-indicators', () => ({
  useLiveIndicators: (options: Record<string, unknown>) => {
    h.liveOptions.push(options)
    return { notLive: h.liveNotLive }
  },
}))

// A tiny real store (via useSyncExternalStore) so add/remove behave like the real hook: synchronous
// from the test's point of view, but through an actual re-render, not a stubbed no-op.
vi.mock('../../../services/indicator-layouts.service', () => ({
  useIndicatorLayout: () => {
    const instances = useSyncExternalStore(
      (onChange) => {
        h.layoutListeners.add(onChange)
        return () => h.layoutListeners.delete(onChange)
      },
      () => h.layoutInstances,
    )
    return {
      state: { kind: 'READY', layoutId: 'L1', version: 1, instances },
      add: (indicatorId: string, parameters: Record<string, unknown>) => {
        h.layoutInstances = [
          ...h.layoutInstances,
          { instanceId: crypto.randomUUID(), indicatorId, parameters, visible: true, style: {} },
        ]
        h.layoutListeners.forEach((listener) => listener())
      },
      update: (instanceId: string, parameters: Record<string, unknown>) => {
        h.layoutInstances = h.layoutInstances.map((i) =>
          i.instanceId === instanceId ? { ...i, parameters } : i,
        )
        h.layoutListeners.forEach((listener) => listener())
      },
      toggleVisible: (instanceId: string, visible: boolean) => {
        h.layoutInstances = h.layoutInstances.map((i) =>
          i.instanceId === instanceId ? { ...i, visible } : i,
        )
        h.layoutListeners.forEach((listener) => listener())
      },
      updateStyle: (instanceId: string, style: Record<string, unknown>) => {
        h.layoutInstances = h.layoutInstances.map((i) =>
          i.instanceId === instanceId ? { ...i, style } : i,
        )
        h.layoutListeners.forEach((listener) => listener())
      },
      reorder: (instanceIds: string[]) => {
        const byId = new Map(h.layoutInstances.map((i) => [i.instanceId, i]))
        h.layoutInstances = instanceIds.flatMap((id) => byId.get(id) ?? [])
        h.layoutListeners.forEach((listener) => listener())
      },
      remove: (instanceId: string) => {
        h.layoutInstances = h.layoutInstances.filter((i) => i.instanceId !== instanceId)
        h.layoutListeners.forEach((listener) => listener())
      },
      conflictNote: null,
    }
  },
}))

// the drawing tools have their own tests; this records only the view identity the chart gives them.
vi.mock('../../drawings/components/drawing-layer', () => ({
  DrawingLayer: (props: Record<string, unknown>) => {
    h.drawingViews.push(props)
    return null
  },
}))

vi.mock('../../../api/use-market-socket', async () => {
  const { useEffect, useRef } = await import('react')
  return {
    // like the real hook: one subscription per (instrument, channel), released on unmount or change
    useMarketSubscription: (
      id: string | null,
      channel: string,
      onEvent: (event: unknown) => void,
    ) => {
      const handler = useRef(onEvent)
      useEffect(() => {
        handler.current = onEvent
      })
      useEffect(() => {
        if (id === null) return undefined
        const entry = { id, channel, deliver: (event: unknown) => handler.current(event) }
        h.subs.push(entry)
        return () => {
          h.subs = h.subs.filter((s) => s !== entry)
          h.released.push(id)
        }
      }, [id, channel])
    },
    useMarketSubscriptionState: () => h.socketState,
  }
})

vi.mock('../../../services/market-data.service', () => ({
  fetchMarketBars: h.fetchMarketBars,
  useChartFreshness: () => ({
    data: h.freshness,
    dataUpdatedAt: Date.UTC(2026, 2, 9, 20, 0, 0),
  }),
  useSourceHistoryLimits: () => ({ data: { intradayDaysByProvider: h.intradayDays } }),
}))

vi.mock('lightweight-charts', () => ({
  ColorType: { Solid: 'solid' },
  CrosshairMode: { Normal: 0 },
  PriceScaleMode: { Normal: 0, Logarithmic: 1, Percentage: 2, IndexedTo100: 3 },
  TrackingModeExitMode: { OnTouchEnd: 0, OnNextTap: 1 },
  CandlestickSeries: 'candlestick',
  HistogramSeries: 'histogram',
  LineSeries: 'line',
  createSeriesMarkers: (_series: unknown, markers: unknown[]) => {
    h.markerSets.push(markers)
    return { setMarkers: (next: unknown[]) => h.markerSets.push(next) }
  },
  createChart: () => {
    h.created += 1
    return {
      addSeries: (kind: string, options: Record<string, unknown>, pane?: number) => {
        const entry = { kind, pane, options }
        h.addedSeries.push(entry)
        return {
          setData: (data: unknown[]) => h.setData.push(data),
          update: (data: unknown, historical?: unknown) =>
            h.updates.push({ kind, data, historical }),
          barsInLogicalRange: () => h.inRange,
          createPriceLine: () => undefined,
          attachPrimitive: () => undefined,
          applyOptions: (next: Record<string, unknown>) => {
            entry.options = { ...entry.options, ...next }
          },
        }
      },
      subscribeCrosshairMove: (listener: (param: unknown) => void) => {
        h.crosshair.push(listener)
      },
      unsubscribeCrosshairMove: (listener: (param: unknown) => void) => {
        h.crosshair = h.crosshair.filter((l) => l !== listener)
      },
      chartElement: () => h.chartElement,
      removeSeries: () => (h.removedSeries += 1),
      panes: () => [{ setStretchFactor: () => undefined }, { setStretchFactor: () => undefined }],
      applyOptions: (next: Record<string, unknown>) => h.chartApplied.push(next),
      setCrosshairPosition: (...args: unknown[]) => h.crosshairPositions.push(args),
      takeScreenshot: () => {
        h.shots += 1
        const canvas = document.createElement('canvas')
        canvas.getContext = (() => ({
          save: () => undefined,
          restore: () => undefined,
          measureText: (text: string) => ({ width: text.length * 8 }),
          fillRect: () => undefined,
          fillText: () => undefined,
          set font(_value: string) {},
          set textBaseline(_value: CanvasTextBaseline) {},
          set fillStyle(_value: string | CanvasGradient | CanvasPattern) {},
        })) as unknown as HTMLCanvasElement['getContext']
        return canvas
      },
      clearCrosshairPosition: () => (h.crosshairCleared += 1),
      priceScale: () => ({
        applyOptions: (next: Record<string, unknown>) => h.scaleApplied.push(next),
      }),
      timeScale: () => ({
        subscribeVisibleLogicalRangeChange: (
          listener: (range: { from: number; to: number }) => void,
        ) => {
          h.rangeListeners.push(listener)
        },
        unsubscribeVisibleLogicalRangeChange: (
          listener: (range: { from: number; to: number }) => void,
        ) => {
          h.rangeListeners = h.rangeListeners.filter((l) => l !== listener)
        },
        getVisibleRange: () => h.visibleRange,
        setVisibleRange: () => undefined,
        scrollToRealTime: () => undefined,
        applyOptions: (next: Record<string, unknown>) => h.timeScaleApplied.push(next),
        width: () => 800,
        subscribeSizeChange: () => undefined,
        unsubscribeSizeChange: () => undefined,
        resetTimeScale: () => (h.resets += 1),
        getVisibleLogicalRange: () => h.logicalRange,
        setVisibleLogicalRange: (range: { from: number; to: number }) => h.logicalSet.push(range),
      }),
      // like the library, removing the chart drops every listener that was registered on it
      remove: () => {
        h.removed += 1
        h.crosshair = []
      },
    }
  },
}))

import { PriceChart } from './price-chart'

function answer(over: Partial<MarketBarsResult> = {}): MarketBarsResult {
  return {
    instrumentId: 'i1',
    timeframeSeconds: 86_400,
    source: { providerId: 'alpaca', feedId: 'iex', quality: 'REAL_TIME' },
    unavailableReason: null,
    qualityChanged: false,
    fallbackReason: null,
    bars: [
      {
        startNs: '1700000000000000000',
        endNs: '1700086400000000000',
        open: '10',
        high: '11',
        low: '9',
        close: '10.5',
        volume: '100',
        vwap: null,
        tradeCount: null,
        sessionKind: 'REGULAR',
        revision: 1,
        settlementState: 'FINAL',
        aggregationOrigin: 'PROVIDER',
      },
    ],
    truncated: false,
    excludedUnknownSession: 0,
    coverage: { complete: true, covered: [], gaps: [] },
    ...over,
  }
}

const PARAM = { name: 'length', kind: 'int', minimum: 1, maximum: 500, choices: [] }

const REGISTRY = [
  {
    indicator_id: 'ema',
    label: 'Exponential Moving Average',
    aliases: [],
    category: 'TREND',
    parameters: [{ ...PARAM, default: 20 }],
    outputs: ['value'],
    recommended_preroll: 100,
    rendering: {
      pane_policy: 'PRICE_OVERLAY',
      plots: [{ output_key: 'value', plot_type: 'LINE', scale_policy: 'PRICE' }],
      reference_lines: [],
      optional_reference_lines: [],
    },
  },
  {
    indicator_id: 'rsi',
    label: 'Relative Strength Index',
    aliases: [],
    category: 'MOMENTUM',
    parameters: [{ ...PARAM, default: 14 }],
    outputs: ['value'],
    recommended_preroll: 100,
    rendering: {
      pane_policy: 'SEPARATE',
      plots: [{ output_key: 'value', plot_type: 'LINE', scale_policy: 'BOUNDED_0_100' }],
      reference_lines: [30, 70],
      optional_reference_lines: [],
    },
  },
  {
    indicator_id: 'obv',
    label: 'On-Balance Volume',
    aliases: [],
    category: 'VOLUME',
    parameters: [],
    outputs: ['value'],
    recommended_preroll: 0,
    rendering: {
      pane_policy: 'SEPARATE',
      plots: [{ output_key: 'value', plot_type: 'LINE', scale_policy: 'AUTOSCALE' }],
      reference_lines: [],
      optional_reference_lines: [],
    },
  },
]

function series(instanceId: string, indicatorId: string) {
  return {
    instance_id: instanceId,
    indicator_id: indicatorId,
    algorithm_version: '1',
    spec_hash: 'x',
    compatibility_profile: 'PLATFORM_V1',
    outputs: ['value'],
    points: [
      { time_ns: '1700000000000000000', values: { value: 10 } },
      { time_ns: '1700086400000000000', values: { value: 11 } },
    ],
    warmup: { first_valid_time_ns: '1700000000000000000', bars_required: 20, bars_available: 2 },
    quality: { gap_quality: 'CLEAN', contains_provisional_bar: false, contains_revised_bar: false },
    error: null,
  }
}

type Request = {
  timeframe: string
  endNs: string
  indicators: { instance_id: string; indicator_id: string; parameters: object }[]
}
const lastRequest = (): Request => h.calcParams.at(-1) as Request

beforeEach(() => {
  h.addedSeries.length = 0
  h.removedSeries = 0
  h.calcParams.length = 0
  h.calcLive.length = 0
  h.liveOptions.length = 0
  h.liveNotLive = []
  h.calculation = { data: undefined, isFetching: false, isError: false }
  h.registry = REGISTRY
  h.fetchMarketBars.mockReset()
  h.created = 0
  h.chartEvents = undefined
  h.markerSets = []
  h.removed = 0
  h.setData.length = 0
  h.layoutInstances = []
  h.crosshair = []
  h.rangeListeners = []
  h.visibleRange = null
  h.inRange = null
  h.freshness = null
  h.logicalRange = null
  h.logicalSet = []
  h.crosshairPositions = []
  h.crosshairCleared = 0
  h.shots = 0
  h.updates = []
  h.subs = []
  h.released = []
  h.socketState = { outcome: undefined, status: 'open' }
  h.intradayDays = new Map()
  h.drawingViews = []
  setAiChartContext(null)
})

describe('PriceChart', () => {
  it('loads the daily chart, shows the bar count and names the server-chosen source', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    expect(await screen.findByText(/1 bars · source IEX via Alpaca \(real time\)/)).toBeTruthy()
    expect(h.fetchMarketBars.mock.calls[0]?.[0]).toMatchObject({
      instrumentId: 'i1',
      timeframeSeconds: 86_400,
      sessionPolicy: 'REGULAR_ONLY',
    })
    expect(screen.getByRole('region', { name: 'AAPL candlestick chart, daily' })).toBeTruthy()
    expect(h.setData.length).toBeGreaterThan(0)
  })

  it('gives drawings the persisted layout identity used for scope filtering', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    expect(h.drawingViews.at(-1)).toMatchObject({
      instrumentId: 'i1',
      layoutId: 'L1',
      chartSlotId: null,
    })
  })

  it('shows the provider notice in the place of guesses, with the way to the setup page', async () => {
    h.fetchMarketBars.mockResolvedValue(
      answer({
        bars: [],
        source: null,
        unavailableReason: 'Tiingo did not accept the token.',
        notice: { code: 'TOKEN_REJECTED', message: 'Tiingo did not accept the token.' },
      }),
    )
    render(<PriceChart instrumentId="i1" symbol="EUR/USD" instrumentType="FX_SPOT_PAIR" />)
    expect(await screen.findByText('Tiingo did not accept the token.')).toBeTruthy()
    const link = screen.getByRole('link', { name: 'Open the setup page' })
    expect(link.getAttribute('href')).toBe('/app/settings/setup')
    expect(screen.getByText(/No candles to show/)).toBeTruthy()
    expect(screen.queryByText(/There is no price data/)).toBeNull()
    expect(screen.queryByRole('button', { name: /history/i })).toBeNull() // nothing may be stored
  })

  it('says so plainly when the server has no data, instead of drawing anything', async () => {
    h.fetchMarketBars.mockResolvedValue(
      answer({ bars: [], source: null, unavailableReason: 'NO_STORED_DATA' }),
    )
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    expect(
      await screen.findByText('There is no price data for this instrument and timeframe yet.'),
    ).toBeTruthy()
  })

  it('shows why there can be no prices in place of an empty chart, but keeps stored bars', async () => {
    h.fetchMarketBars.mockResolvedValue(
      answer({ bars: [], source: null, unavailableReason: 'NO_STORED_DATA' }),
    )
    const { unmount } = render(
      <PriceChart instrumentId="i1" symbol="AAPL" locked={<p>why there is nothing</p>} />,
    )
    expect(await screen.findByText('why there is nothing')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '15m' })).toBeNull() // no dead controls
    unmount()

    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" locked={<p>why there is nothing</p>} />)
    await screen.findByText(/\d bars/)
    expect(screen.queryByText('why there is nothing')).toBeNull()
  })

  it('shows an error state without inventing data when the request fails', async () => {
    h.fetchMarketBars.mockRejectedValue(new Error('boom'))
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    expect(
      await screen.findByText('The chart data could not be loaded. Nothing was changed.'),
    ).toBeTruthy()
  })

  it('a timeframe button reloads with that timeframe on the same canvas', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: '15m' }))
    await waitFor(() =>
      expect(h.fetchMarketBars.mock.calls.at(-1)?.[0]).toMatchObject({ timeframeSeconds: 900 }),
    )
    expect(screen.getByRole('button', { name: '15m' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: '1D' }).getAttribute('aria-pressed')).toBe('false')
    expect(h.created).toBe(1) // one canvas for the component's lifetime
  })

  it('every timeframe is a real button in an accessible group', () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    const group = screen.getByRole('group', { name: 'Timeframe for AAPL' })
    expect(group.querySelectorAll('button')).toHaveLength(7)
  })

  it('destroys the chart on unmount', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    view.unmount()
    expect(h.removed).toBe(1)
  })

  describe('lifecycle (M5.239 items 18-25, 182)', () => {
    it('Strict Mode leaves exactly one live chart and the same listeners as a normal mount', async () => {
      h.fetchMarketBars.mockResolvedValue(answer())
      const plain = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars/)
      const plainListeners = h.crosshair.length
      expect(h.created - h.removed).toBe(1)
      plain.unmount()
      expect(h.created).toBe(h.removed)

      h.created = 0
      h.removed = 0
      h.crosshair = []
      const strict = render(
        <StrictMode>
          <PriceChart instrumentId="i1" symbol="AAPL" />
        </StrictMode>,
      )
      await screen.findByText(/\d bars/)
      expect(h.created - h.removed).toBe(1) // the throwaway first mount was destroyed
      expect(h.crosshair.length).toBe(plainListeners) // no listener left over from it
      strict.unmount()
      expect(h.created).toBe(h.removed)
      expect(h.crosshair).toEqual([]) // every crosshair listener was released
    })

    it('a remount creates one chart, and fifty mount/unmount cycles leave none behind', async () => {
      h.fetchMarketBars.mockResolvedValue(answer())
      for (let i = 0; i < 50; i += 1) {
        const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
        expect(h.created - h.removed).toBe(1)
        view.unmount()
        expect(h.created - h.removed).toBe(0)
      }
      expect(h.created).toBe(50)
      expect(h.removed).toBe(50)
      expect(h.crosshair).toEqual([])
    })

    it('an instrument switch keeps the one chart instead of building another', async () => {
      h.fetchMarketBars.mockResolvedValue(answer())
      const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars/)
      view.rerender(<PriceChart instrumentId="i2" symbol="NVDA" />)
      await waitFor(() =>
        expect(h.fetchMarketBars.mock.calls.at(-1)?.[0]).toMatchObject({ instrumentId: 'i2' }),
      )
      expect(h.created).toBe(1)
      expect(h.removed).toBe(0)
    })
  })

  it('adds an EMA overlay from the server calculation on the price pane', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    expect(screen.getByRole('list', { name: 'Indicators on the chart' }).textContent).toContain(
      'EMA (20)',
    )
    // the request is an id and its parameters: the browser calculates nothing
    expect(lastRequest().indicators).toMatchObject([
      { indicator_id: 'ema', parameters: { length: 20 } },
    ])
    const id = lastRequest().indicators[0]!.instance_id
    h.calculation = {
      data: {
        instrument_id: 'i1',
        timeframe: '1D',
        series: [series(id, 'ema')],
        unavailable_reason: null,
      },
      isFetching: false,
      isError: false,
    }
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Relative Strength Index' }))
    await waitFor(() =>
      expect(h.addedSeries.some((a) => a.kind === 'line' && a.pane === 0)).toBe(true),
    )
  })

  it('subscribes the visible indicators live, on a request that live bars do not change (M6.130)', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    expect(h.liveOptions.at(-1)).toMatchObject({ enabled: false, instances: [] }) // nothing chosen
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    const options = h.liveOptions.at(-1)!
    const request = lastRequest()
    expect(options).toMatchObject({
      enabled: true,
      instrumentId: 'i1',
      timeframe: request.timeframe,
      sessionPolicy: 'REGULAR_ONLY', // the policy the stored calculation asks for
      instances: [
        {
          instance_id: request.indicators[0]!.instance_id,
          indicator_id: 'ema',
          parameters: { length: 20 },
        },
      ],
      // live values are merged into exactly the calculation this chart holds
      calculationKey: ['indicators', 'calculate', request],
    })
    expect(h.calcLive.at(-1)).toBe(true) // so it is not refetched behind the live values' back
    // the end of the request is a UTC midnight, so a new live bar does not move it
    expect(BigInt(request.endNs) % 86_400_000_000_000n).toBe(0n)
  })

  it('does not subscribe indicators live for an instrument that is not trading', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" instrumentStatus="DELISTED" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    expect(h.liveOptions.at(-1)).toMatchObject({ enabled: false })
    expect(h.calcLive.at(-1)).toBe(false)
  })

  it('says which indicator is not updating live instead of hiding it', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    h.liveNotLive = [{ instanceId: 'x1', reason: 'SESSION_ANCHORS_NOT_AVAILABLE' }]
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    expect(screen.getByText(/not updating live \(SESSION_ANCHORS_NOT_AVAILABLE\)/)).toBeTruthy()
  })

  it('an oscillator gets its own pane with a bounded 0-100 range', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Relative Strength Index' }))
    const id = lastRequest().indicators[0]!.instance_id
    h.calculation = {
      data: {
        instrument_id: 'i1',
        timeframe: '1D',
        series: [series(id, 'rsi')],
        unavailable_reason: null,
      },
      isFetching: false,
      isError: false,
    }
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    await waitFor(() => {
      const rsi = h.addedSeries.find((a) => a.kind === 'line' && a.pane === 1)
      expect(rsi).toBeTruthy()
      expect(typeof rsi!.options.autoscaleInfoProvider).toBe('function')
    })
  })

  describe('indicator picker keyboard (M6.250, M6.266)', () => {
    async function openPicker(): Promise<HTMLElement> {
      h.fetchMarketBars.mockResolvedValue(answer())
      render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars/)
      const trigger = screen.getByRole('button', { name: 'Indicators' })
      await userEvent.click(trigger)
      return trigger
    }
    const panel = () => screen.queryByRole('region', { name: 'Add an indicator' })

    it('opening the picker puts focus in the search box', async () => {
      await openPicker()
      expect(document.activeElement).toBe(screen.getByLabelText('Search indicators'))
    })

    it('choosing a result with the keyboard closes the picker and keeps focus on its button', async () => {
      const trigger = await openPicker()
      await userEvent.keyboard('{Tab}{Enter}') // search box -> first result -> choose it
      expect(panel()).toBeNull()
      expect(document.activeElement).toBe(trigger) // not <body>: the keyboard user keeps their place
    })

    it('Escape in the search box closes the picker and returns focus to its button', async () => {
      const trigger = await openPicker()
      await userEvent.keyboard('{Escape}')
      expect(panel()).toBeNull()
      expect(document.activeElement).toBe(trigger)
    })

    it('Escape on the button closes the picker too, and does nothing when it is closed', async () => {
      const trigger = await openPicker()
      trigger.focus()
      await userEvent.keyboard('{Escape}')
      expect(panel()).toBeNull()
      await userEvent.keyboard('{Escape}') // already closed: harmless
      expect(panel()).toBeNull()
      expect(document.activeElement).toBe(trigger)
    })

    it('clears the search text when it closes', async () => {
      await openPicker()
      await userEvent.keyboard('relative')
      await userEvent.keyboard('{Escape}')
      await userEvent.keyboard('{Enter}') // reopen from the focused button
      expect((screen.getByLabelText('Search indicators') as HTMLInputElement).value).toBe('')
    })
  })

  describe('indicator legend (M6.179-M6.181, M6.275)', () => {
    async function withEma(): Promise<void> {
      h.fetchMarketBars.mockResolvedValue(answer())
      render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars/)
      await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
      await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
      const id = lastRequest().indicators[0]!.instance_id
      h.calculation = {
        data: {
          instrument_id: 'i1',
          timeframe: '1D',
          series: [series(id, 'ema')],
          unavailable_reason: null,
        },
        isFetching: false,
        isError: false,
      }
      await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
      await userEvent.click(screen.getByRole('button', { name: 'Relative Strength Index' }))
    }
    const legend = () => screen.getByRole('group', { name: 'Indicator values' })
    // a real pointer on the chart (the controller only trusts the crosshair while one is there)
    const crosshairAt = (time: number | undefined) =>
      act(() => {
        h.chartElement.dispatchEvent(new Event('pointermove'))
        h.crosshair.forEach((listener) => listener({ time }))
      })
    const pointerLeaves = () =>
      act(() => void h.chartElement.dispatchEvent(new Event('pointerleave')))

    it('shows the latest value until the pointer is on a bar, then that bar, then latest again', async () => {
      await withEma()
      await waitFor(() => expect(legend().textContent).toContain('EMA (20)'))
      expect(legend().textContent).toContain('11.00') // latest, no crosshair yet
      // reads as words for assistive technology, not "EMA (20)11.00"
      expect(legend().textContent).toContain('EMA (20) 11.00')
      crosshairAt(1_700_000_000)
      expect(legend().textContent).toContain('10.00')
      expect(legend().textContent).not.toContain('11.00')
      pointerLeaves()
      expect(legend().textContent).toContain('11.00')
    })

    it('ignores a crosshair the chart moved on its own while no pointer is on it', async () => {
      await withEma()
      await waitFor(() => expect(legend().textContent).toContain('EMA (20)'))
      // e.g. the library repositioning its crosshair when data loads: a time, but nobody pointing
      act(() => h.crosshair.forEach((listener) => listener({ time: 1_700_000_000 })))
      expect(legend().textContent).toContain('11.00')
      expect(legend().textContent).not.toContain('10.00')
    })

    it('shows no number, never a zero, on a bar the indicator has no value for', async () => {
      await withEma()
      await waitFor(() => expect(legend().textContent).toContain('EMA (20)'))
      crosshairAt(1_699_999_000) // before the first value
      expect(legend().textContent).toContain('—')
      expect(legend().textContent).not.toMatch(/\b0\.00\b/)
    })

    it('is not a live region, so moving the pointer is never announced', async () => {
      await withEma()
      await waitFor(() => expect(legend().textContent).toContain('EMA (20)'))
      expect(legend().closest('[aria-live]')).toBeNull()
      expect(legend().getAttribute('aria-live')).toBeNull()
    })

    it('renders nothing when no indicator is chosen', async () => {
      h.fetchMarketBars.mockResolvedValue(answer())
      const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars/)
      expect(screen.queryByRole('group', { name: 'Indicator values' })).toBeNull()
      expect(view.container.querySelector('.min-h-5')).toBeNull() // no empty strip either
    })

    it('holds its line open, silently, while a chosen indicator is still calculating', async () => {
      h.fetchMarketBars.mockResolvedValue(answer())
      const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars/)
      await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
      await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
      // chosen, but no calculation has arrived: space reserved so the chart will not jump later
      const spacer = view.container.querySelector('.min-h-5')
      expect(spacer?.getAttribute('aria-hidden')).toBe('true')
      expect(screen.queryByRole('group', { name: 'Indicator values' })).toBeNull()
    })

    it('listens to the chart crosshair once, however often it re-renders', async () => {
      await withEma()
      await waitFor(() => expect(legend().textContent).toContain('EMA (20)'))
      // one listener for the indicator legend and one for the price legend, both on the chart's
      // single crosshair; moving the pointer or re-rendering never adds another
      expect(h.crosshair).toHaveLength(2)
      crosshairAt(1_700_000_000)
      crosshairAt(1_700_086_400)
      expect(h.crosshair).toHaveLength(2)
    })
  })

  it('says why indicators cannot be drawn instead of hiding them', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    h.calculation = {
      data: {
        instrument_id: 'i1',
        timeframe: '1D',
        series: [],
        unavailable_reason: 'No stored market data for this instrument.',
      },
      isFetching: false,
      isError: false,
    }
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    expect(await screen.findByText('No stored market data for this instrument.')).toBeTruthy()
  })

  it('removing an indicator takes it off the list', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove EMA (20)' }))
    expect(screen.queryByText('EMA (20)')).toBeNull()
  })

  it('reordering moves an indicator relative to its siblings (M6.190)', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Relative Strength Index' }))
    const list = screen.getByRole('list', { name: 'Indicators on the chart' })
    const order = () =>
      within(list)
        .getAllByRole('listitem')
        .map((li) => li.textContent)
    expect(order()[0]).toContain('EMA')
    expect(order()[1]).toContain('RSI')

    // the ends of the list cannot move further in that direction
    expect(
      (screen.getByRole('button', { name: 'Move EMA (20) up' }) as HTMLButtonElement).disabled,
    ).toBe(true)
    expect(
      (screen.getByRole('button', { name: 'Move RSI (14) down' }) as HTMLButtonElement).disabled,
    ).toBe(true)

    await userEvent.click(screen.getByRole('button', { name: 'Move RSI (14) up' }))
    await waitFor(() => expect(order()[0]).toContain('RSI'))
    expect(order()[1]).toContain('EMA')
  })

  it('editing an indicator applies new parameters, which recalculate, and Cancel changes nothing', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    expect(screen.queryByRole('dialog')).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'EMA (20) settings' }))
    const dialog = screen.getByRole('dialog', { name: 'Exponential Moving Average settings' })
    const field = within(dialog).getByLabelText('Length')
    expect((field as HTMLInputElement).value).toBe('20')

    // Cancel leaves the stored parameters untouched
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(lastRequest().indicators[0]).toMatchObject({ parameters: { length: 20 } })

    await userEvent.click(screen.getByRole('button', { name: 'EMA (20) settings' }))
    const reopened = screen.getByRole('dialog')
    const lengthField = within(reopened).getByLabelText('Length')
    await userEvent.clear(lengthField)
    await userEvent.type(lengthField, '50')
    const apply = within(reopened).getByRole('button', { name: 'Apply' })
    expect((apply as HTMLButtonElement).disabled).toBe(false)
    await userEvent.click(apply)

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('list', { name: 'Indicators on the chart' }).textContent).toContain(
      'EMA (50)',
    )
    await waitFor(() =>
      expect(lastRequest().indicators[0]).toMatchObject({ parameters: { length: 50 } }),
    )
  })

  it('Apply is disabled while the draft is invalid or unchanged', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    await userEvent.click(screen.getByRole('button', { name: 'EMA (20) settings' }))
    const dialog = screen.getByRole('dialog')
    const apply = within(dialog).getByRole('button', { name: 'Apply' })
    expect((apply as HTMLButtonElement).disabled).toBe(true) // unchanged

    const field = within(dialog).getByLabelText('Length')
    await userEvent.clear(field)
    await userEvent.type(field, '0')
    expect((apply as HTMLButtonElement).disabled).toBe(true) // below the minimum
    expect(within(dialog).getByRole('alert').textContent).toMatch(/at least 1/)
  })

  it('Escape closes the settings dialog and returns focus to its trigger (M6.347 item 276)', async () => {
    // Regression test: the settings dialog used to be a hand-rolled `<div role="dialog">` with no
    // Escape handling, no focus trap and no returned focus — found while auditing the acceptance
    // inventory, fixed by rebuilding it on the same Radix Dialog primitive as the app's other
    // dialogs (save-to-watchlist, the AI placeholder dialog).
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    const trigger = screen.getByRole('button', { name: 'EMA (20) settings' })
    await userEvent.click(trigger)
    expect(screen.getByRole('dialog')).toBeTruthy()

    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
    await waitFor(() => expect(document.activeElement).toBe(trigger))
  })

  it('hiding an indicator keeps it on the list but stops calculating and drawing it', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    const id = lastRequest().indicators[0]!.instance_id
    h.calculation = {
      data: {
        instrument_id: 'i1',
        timeframe: '1D',
        series: [series(id, 'ema')],
        unavailable_reason: null,
      },
      isFetching: false,
      isError: false,
    }
    // `h.calculation` is a plain variable, not React state: force a re-render (a new array
    // reference through the same real store add/remove goes through) so the component picks it
    // up, the same way a real recalculation answer arriving would.
    act(() => {
      h.layoutInstances = [...h.layoutInstances]
      h.layoutListeners.forEach((listener) => listener())
    })
    await waitFor(() => expect(h.addedSeries.some((a) => a.kind === 'line')).toBe(true))

    await userEvent.click(screen.getByRole('button', { name: 'Hide EMA (20)' }))
    // still on the list (parameters kept), just not requested or drawn any more
    expect(screen.getByRole('list', { name: 'Indicators on the chart' }).textContent).toContain(
      'EMA (20)',
    )
    await waitFor(() => expect(lastRequest()).toBeNull())
    await waitFor(() => expect(h.removedSeries).toBe(1))

    await userEvent.click(screen.getByRole('button', { name: 'Show EMA (20)' }))
    await waitFor(() => expect(lastRequest()?.indicators).toMatchObject([{ indicator_id: 'ema' }]))
  })

  it('a style edit (colour, width) applies immediately, no separate Apply, and updates the chart (M6.172)', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    const id = lastRequest().indicators[0]!.instance_id
    h.calculation = {
      data: {
        instrument_id: 'i1',
        timeframe: '1D',
        series: [series(id, 'ema')],
        unavailable_reason: null,
      },
      isFetching: false,
      isError: false,
    }
    act(() => {
      h.layoutInstances = [...h.layoutInstances]
      h.layoutListeners.forEach((listener) => listener())
    })
    await waitFor(() => expect(h.addedSeries.some((a) => a.kind === 'line')).toBe(true))
    const defaultColor = h.addedSeries.at(-1)!.options.color

    await userEvent.click(screen.getByRole('button', { name: 'EMA (20) settings' }))
    const dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Custom colour' }))
    // applies immediately (no Apply click) and the SAME series is recoloured, not recreated
    await waitFor(() => expect(h.addedSeries.at(-1)!.options.color).not.toBe(defaultColor))
    expect(screen.getByRole('dialog')).toBeTruthy() // the dialog stays open

    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Line width' }), '4')
    await waitFor(() => expect(h.addedSeries.at(-1)!.options.lineWidth).toBe(4))
  })

  it('an indicator with no parameters offers no settings button', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'On-Balance Volume' }))
    expect(screen.getByRole('list', { name: 'Indicators on the chart' }).textContent).toContain(
      'OBV',
    )
    expect(screen.queryByRole('button', { name: /settings$/ })).toBeNull()
  })

  it('offers at most eight indicators at a time', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars/)
    for (let i = 0; i < 8; i += 1) {
      await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
      await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    }
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    expect(screen.getByText(/At most 8 indicators/)).toBeTruthy()
    const add = screen.getByRole('button', { name: 'Exponential Moving Average' })
    expect((add as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('events on the chart (M9.25)', () => {
  function event(id: string, availableAt: string, over: Record<string, unknown> = {}) {
    return {
      event_id: id,
      event_type: 'REGULATORY_FILING',
      // it happened days before this app knew of it: the marker follows when it was KNOWN
      event_time: '2023-11-10T00:00:00Z',
      first_public_observed_at: availableAt,
      confidence: 'STRUCTURED_PRIMARY',
      status: 'ACTIVE',
      headline: `Filing ${id}`,
      source_name: 'SEC filings',
      source_url: 'https://www.sec.gov/x',
      source_status: 'ACTIVE',
      primary_source_news_id: null,
      classification_rule: 'sec.form_type',
      taxonomy_version: '1',
      source_count: 1,
      scope: 'INSTRUMENT',
      entities: [],
      ...over,
    }
  }

  it('marks events on the bar open when they became known, stacks a busy bar, lists them all', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    // the one bar runs 1_700_000_000s to 1_700_086_400s
    h.chartEvents = [
      event('a', '2023-11-14T22:00:00Z'), // before the data (the bar opens 22:13:20)
      event('b', '2023-11-15T02:00:00Z'), // inside the bar
      event('c', '2023-11-15T05:00:00Z'), // inside the bar: a stack of two
      event('d', '2023-11-16T12:00:00Z'), // after the newest bar
    ]
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    await waitFor(() => {
      const last = h.markerSets.at(-1) as { time: number; text: string }[] | undefined
      expect(last?.map((m) => [m.time, m.text])).toEqual([[1_700_000_000, '2']])
    })
    // all four are in the list, newest first as the server sent them, with the facts of a popup
    const summary = screen.getByText('Events on this chart (4)')
    await userEvent.click(summary)
    const list = screen.getByRole('list', { name: 'Events on this chart, newest first' })
    expect(within(list).getAllByRole('link')).toHaveLength(4)
    expect(list.textContent).toContain('Filing b')
    expect(list.textContent).toContain('SEC filings')
    expect(
      screen.getByText(/marked on the bar that was open when this app first knew/),
    ).toBeTruthy()
  })

  it('marks events that arrive after the chart is already drawn', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    const { rerender } = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    expect((h.markerSets.at(-1) ?? []).length).toBe(0)
    h.chartEvents = [event('late', '2023-11-15T02:00:00Z')]
    rerender(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await waitFor(() => expect((h.markerSets.at(-1) as unknown[]).length).toBe(1))
    expect(screen.getByText('Events on this chart (1)')).toBeTruthy()
  })

  it('shows a retracted event with its status in the list, and draws nothing when there are none', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    h.chartEvents = [event('r', '2023-11-15T02:00:00Z', { source_status: 'RETRACTED' })]
    const { unmount } = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    await userEvent.click(screen.getByText('Events on this chart (1)'))
    expect(
      screen.getByRole('list', { name: 'Events on this chart, newest first' }).textContent,
    ).toContain('Retracted')
    unmount()
    h.chartEvents = []
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    expect(screen.queryByText(/Events on this chart/)).toBeNull()
    expect((h.markerSets.at(-1) ?? []).length).toBe(0)
  })
})

describe('what the assistant is told about the chart (M10.14)', () => {
  // the library tells the controller the viewport moved; the controller reports its range
  const scroll = (from: number, to: number) => {
    h.visibleRange = { from, to }
    h.inRange = { barsBefore: 0, barsAfter: 0 }
    h.rangeListeners.forEach((listener) => listener({ from: 0, to: 10 }))
  }

  it('publishes the instrument, timeframe and visible range once the viewport is known', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    expect(getAiChartContext()).toBeNull() // nothing is claimed before the chart knows its range
    act(() => scroll(1_700_000_000, 1_700_086_400))
    expect(getAiChartContext()).toEqual({
      instrumentId: 'i1',
      symbol: 'AAPL',
      timeframeLabel: '1D',
      timeframeSeconds: 86_400,
      visibleFrom: '2023-11-14T22:13:20.000Z',
      visibleTo: '2023-11-15T22:13:20.000Z',
      sessionMode: 'REGULAR_ONLY',
      scaleMode: 'PRICE',
    })
  })

  it('follows the viewport as it moves', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    act(() => scroll(1_700_000_000, 1_700_086_400))
    act(() => scroll(1_700_100_000, 1_700_200_000))
    expect(getAiChartContext()).toMatchObject({
      visibleFrom: new Date(1_700_100_000_000).toISOString(),
      visibleTo: new Date(1_700_200_000_000).toISOString(),
    })
  })

  it('withdraws the claim when the timeframe changes and publishes the new one with the next range', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    const user = userEvent.setup()
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    act(() => scroll(1_700_000_000, 1_700_086_400))
    await user.click(screen.getByRole('button', { name: '15m' }))
    expect(getAiChartContext()).toBeNull()
    act(() => scroll(1_700_000_000, 1_700_003_600))
    expect(getAiChartContext()).toMatchObject({ timeframeLabel: '15m', timeframeSeconds: 900 })
  })

  it('withdraws the claim when the instrument changes', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    const { rerender } = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    act(() => scroll(1_700_000_000, 1_700_086_400))
    rerender(<PriceChart instrumentId="i2" symbol="MSFT" />)
    expect(getAiChartContext()).toBeNull()
    act(() => scroll(1_700_000_000, 1_700_086_400))
    expect(getAiChartContext()).toMatchObject({ instrumentId: 'i2', symbol: 'MSFT' })
  })

  it('withdraws the claim when the chart goes away', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    const { unmount } = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/1 bars/)
    act(() => scroll(1_700_000_000, 1_700_086_400))
    expect(getAiChartContext()).not.toBeNull()
    unmount()
    expect(getAiChartContext()).toBeNull()
  })
})

describe('PriceChart view controls (05-B1, 05-B2, 05-B3, 05-B6, 05-B14, 05-B15)', () => {
  beforeEach(() => {
    clearChartPreferences()
    h.chartApplied.length = 0
    h.scaleApplied.length = 0
    h.timeScaleApplied.length = 0
    h.resets = 0
  })

  const lastScaleMode = (): unknown => [...h.scaleApplied].reverse().find((o) => 'mode' in o)?.mode
  const zero = (): MarketBarsResult => {
    const base = answer()
    return {
      ...base,
      bars: [{ ...base.bars[0]!, open: '0', high: '0', low: '0', close: '0' }],
    }
  }
  const loadedWith = async (props: Record<string, unknown> = {}, bars = answer()) => {
    h.fetchMarketBars.mockResolvedValue(bars)
    const view = render(<PriceChart instrumentId="i1" symbol="AAPL" {...props} />)
    await screen.findByText(/bars · source/)
    return view
  }
  const stored = (): Record<string, unknown> =>
    (loadChartPreferencesRaw() ?? {}) as Record<string, unknown>

  it('offers the four scale modes and applies the one chosen, remembering it', async () => {
    const changes: unknown[] = []
    await loadedWith({ onRouteChange: (c: unknown) => changes.push(c) })
    const group = screen.getByRole('group', { name: 'Price scale for AAPL' })
    expect(
      within(group)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['Price', 'Log', '%', 'Indexed'])
    expect(lastScaleMode()).toBe(0)
    await userEvent.click(within(group).getByRole('button', { name: 'Log' }))
    expect(lastScaleMode()).toBe(1)
    expect(within(group).getByRole('button', { name: 'Log' }).getAttribute('aria-pressed')).toBe(
      'true',
    )
    expect(stored().scaleMode).toBe('LOG')
    expect(changes).toEqual([{ scale: 'LOG' }])
  })

  it('starts from the route, then from the stored choice', async () => {
    saveChartPreferencesRaw({ version: 1, scaleMode: 'PERCENT' })
    const first = await loadedWith()
    expect(lastScaleMode()).toBe(2)
    first.unmount()
    h.scaleApplied.length = 0
    await loadedWith({ route: { timeframe: null, session: null, scale: 'INDEXED' } })
    expect(lastScaleMode()).toBe(3)
  })

  it('disables the log scale, with its reason, when a price is not above zero', async () => {
    await loadedWith({}, zero())
    const log = screen.getByRole('button', { name: 'Log' }) as HTMLButtonElement
    await waitFor(() => expect(log.disabled).toBe(true))
    expect(log.title).toBe('A logarithmic scale needs every price to be above zero.')
    expect((screen.getByRole('button', { name: 'Price' }) as HTMLButtonElement).disabled).toBe(
      false,
    )
  })

  it('falls back to the price scale when the chosen mode stops making sense', async () => {
    saveChartPreferencesRaw({ version: 1, scaleMode: 'LOG' })
    await loadedWith({}, zero())
    await waitFor(() => expect(lastScaleMode()).toBe(0))
    expect(screen.getByRole('button', { name: 'Price' }).getAttribute('aria-pressed')).toBe('true')
  })

  it('hides and shows volume, and remembers the choice', async () => {
    await loadedWith()
    const volume = screen.getByRole('button', { name: 'Volume' })
    expect(volume.getAttribute('aria-pressed')).toBe('true')
    await userEvent.click(volume)
    expect(volume.getAttribute('aria-pressed')).toBe('false')
    const histogram = h.addedSeries.find(
      (s) => s.kind === 'histogram' && s.options.priceScaleId === 'volume',
    )
    expect(histogram?.options.visible).toBe(false)
    expect(stored().showVolume).toBe(false)
    await userEvent.click(volume)
    expect(histogram?.options.visible).toBe(true)
  })

  it('lets an equity choose regular or extended hours and asks the server for the choice', async () => {
    const changes: unknown[] = []
    await loadedWith({
      instrumentType: 'EQUITY_COMMON',
      onRouteChange: (c: unknown) => changes.push(c),
    })
    const group = screen.getByRole('group', { name: 'Session' })
    expect(
      within(group).getByRole('button', { name: 'Regular hours' }).getAttribute('aria-pressed'),
    ).toBe('true')
    await userEvent.click(within(group).getByRole('button', { name: 'Extended hours' }))
    await waitFor(() =>
      expect(h.fetchMarketBars.mock.calls.at(-1)?.[0]).toMatchObject({
        sessionPolicy: 'EXTENDED',
      }),
    )
    expect(changes).toContainEqual({ session: 'EXTENDED' })
  })

  it('shows crypto as 24/7 with nothing to choose, and asks for the continuous session', async () => {
    await loadedWith({ instrumentType: 'CRYPTO_SPOT_PAIR' })
    expect(screen.queryByRole('group', { name: 'Session' })).toBeNull()
    expect(screen.getByText(/Session: 24\/7/)).toBeTruthy()
    expect(h.fetchMarketBars.mock.calls[0]?.[0]).toMatchObject({ sessionPolicy: 'CONTINUOUS' })
  })

  it('ignores a stored extended choice on a market that does not offer one', async () => {
    saveChartPreferencesRaw({ version: 1, sessionMode: 'EXTENDED' })
    await loadedWith({ instrumentType: 'CRYPTO_SPOT_PAIR' })
    expect(h.fetchMarketBars.mock.calls[0]?.[0]).toMatchObject({ sessionPolicy: 'CONTINUOUS' })
  })

  it('tells the assistant the session and the scale actually shown', async () => {
    await loadedWith({ instrumentType: 'CRYPTO_SPOT_PAIR' })
    await userEvent.click(screen.getByRole('button', { name: '%' }))
    h.visibleRange = { from: 1_700_000_000, to: 1_700_086_400 }
    h.inRange = { barsBefore: 0, barsAfter: 0 }
    act(() => h.rangeListeners.forEach((l) => l({ from: 0, to: 1 })))
    await waitFor(() => expect(getAiChartContext()).not.toBeNull())
    expect(getAiChartContext()).toMatchObject({ sessionMode: 'CONTINUOUS', scaleMode: 'PERCENT' })
  })

  it('changes the time labels only: the zone choice reaches the library as formatters', async () => {
    await loadedWith({ instrumentType: 'EQUITY_COMMON', venueMic: 'XNAS' })
    const lastFormat = (): ((t: number) => string) =>
      (h.chartApplied.at(-1) as { timeScale: { tickMarkFormatter: (t: number) => string } })
        .timeScale.tickMarkFormatter
    const march9 = Date.UTC(2026, 2, 9, 14, 30) / 1000
    expect(lastFormat()(march9)).toBe('10:30') // the exchange's own clock by default
    await userEvent.selectOptions(screen.getByLabelText('Time labels'), 'UTC')
    expect(lastFormat()(march9)).toBe('14:30')
    expect(stored().displayTimezone).toBe('UTC')
  })

  it('resets the view from the button and from a double click on the chart', async () => {
    await loadedWith()
    await userEvent.click(screen.getByRole('button', { name: 'Reset view' }))
    expect(h.resets).toBe(1)
    await userEvent.dblClick(screen.getByRole('region', { name: /AAPL candlestick chart/ }))
    expect(h.resets).toBe(2)
  })

  it('frames the latest bars once per identity, not on every update', async () => {
    await loadedWith()
    const framed = (): number => h.timeScaleApplied.filter((o) => 'rightOffsetPixels' in o).length
    await waitFor(() => expect(framed()).toBe(1))
    expect(h.timeScaleApplied.find((o) => 'rightOffsetPixels' in o)).toMatchObject({
      rightOffsetPixels: 64,
    })
    await userEvent.click(screen.getByRole('button', { name: '1h' }))
    await waitFor(() => expect(framed()).toBe(2)) // a new timeframe is a new identity
  })

  it('uses the phone frame and folds the options when the screen is narrow', async () => {
    const original = window.matchMedia
    window.matchMedia = ((query: string) => ({
      matches: query.includes('max-width: 639px'),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })) as unknown as typeof window.matchMedia
    try {
      await loadedWith()
      await waitFor(() =>
        expect(h.timeScaleApplied.find((o) => 'rightOffsetPixels' in o)).toMatchObject({
          rightOffsetPixels: 32,
        }),
      )
      expect(screen.getByText('Chart options').tagName).toBe('SUMMARY')
      expect(screen.getByRole('button', { name: 'Reset view' })).toBeTruthy() // folded, not removed
    } finally {
      window.matchMedia = original
    }
  })

  it('remembers the timeframe per asset class and writes it to the route', async () => {
    const changes: unknown[] = []
    await loadedWith({
      instrumentType: 'CRYPTO_SPOT_PAIR',
      onRouteChange: (c: unknown) => changes.push(c),
    })
    await userEvent.click(screen.getByRole('button', { name: '5m' }))
    expect(stored().lastTimeframeByClass).toEqual({ CRYPTO: '5m' })
    expect(changes).toEqual([{ timeframe: '5m' }])
  })
})

describe('PriceChart price legend (05-B4)', () => {
  const priceLegend = (): HTMLElement => screen.getByRole('group', { name: 'Price values' })

  it('shows the newest bar with the canonical strings, then the bar under the pointer', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars · source/)
    await waitFor(() => expect(priceLegend().textContent).toContain('C 10.5'))
    expect(priceLegend().textContent).toContain('O 10 ')
    expect(priceLegend().textContent).toContain('H 11 ')
    expect(priceLegend().textContent).toContain('L 9 ')
    expect(priceLegend().textContent).toContain('Latest')
    act(() => {
      h.chartElement.dispatchEvent(new Event('pointermove'))
      h.crosshair.forEach((listener) => listener({ time: 1_700_000_000 }))
    })
    await waitFor(() => expect(priceLegend().textContent).toContain('Bar '))
    expect(priceLegend().textContent).toContain('C 10.5')
  })

  it('tolerates a crosshair event with no time and no series data', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars · source/)
    act(() => {
      h.chartElement.dispatchEvent(new Event('pointermove'))
      h.crosshair.forEach((listener) => listener({ time: undefined }))
      h.crosshair.forEach((listener) => listener({}))
      h.crosshair.forEach((listener) => listener({ time: 1_700_000_000, seriesData: undefined }))
    })
    await waitFor(() => expect(priceLegend().textContent).toContain('C '))
    expect(screen.getByRole('region', { name: /AAPL candlestick chart/ })).toBeTruthy()
  })
})

describe('PriceChart source, freshness and status (05-B5)', () => {
  const sourceList = (): HTMLElement => screen.getByRole('list', { name: 'Data source' })

  it('names the source the server chose and what it can and cannot be trusted for', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars · source/)
    const items = within(sourceList()).getAllByRole('listitem')
    expect(items[0]!.textContent).toBe('IEX via Alpaca')
    expect(items[0]!.title).toMatch(/not consolidated/)
  })

  it('shows the freshness the server reports and its reason, and none before it answers', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars · source/)
    expect(within(sourceList()).queryByText(/LIVE|STALE|OFFLINE/)).toBeNull()
    h.freshness = {
      freshness: 'STALE',
      ageSeconds: 900,
      reason: 'no recent event while the market is trading',
      source: { providerId: 'alpaca', feedId: 'iex', quality: 'x' },
    }
    view.rerender(<PriceChart instrumentId="i1" symbol="AAPL" />)
    const chip = within(sourceList()).getByText(/^STALE · IEX · last update /)
    expect(chip.title).toBe('no recent event while the market is trading')
  })

  it('a stale value says when it last arrived: the answer time less the age the server gave', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    h.freshness = {
      freshness: 'STALE',
      ageSeconds: 900,
      reason: 'no recent event while the market is trading',
      source: { providerId: 'alpaca', feedId: 'iex', quality: 'x' },
    }
    render(
      <PriceChart
        instrumentId="i1"
        symbol="AAPL"
        instrumentType="CRYPTO_SPOT_PAIR"
        venueMic={null}
      />,
    )
    await screen.findByText(/\d bars · source/)
    // 20:00 UTC less 15 minutes, in the crypto exchange's zone (UTC)
    expect(
      within(sourceList()).getByText(/^STALE · IEX · last update 09\/03\/2026, 19:45$/),
    ).toBeTruthy()
    h.freshness = { ...(h.freshness as object), freshness: 'LIVE', reason: 'ok' }
  })

  it('says in words that the instrument is not active, over a chart that still draws', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" instrumentStatus="DELISTED" />)
    await screen.findByText(/bars · source/)
    expect(within(sourceList()).getByText('Not active · delisted')).toBeTruthy()
    expect(
      screen.getByText('This instrument is no longer active. Live updates are not available.'),
    ).toBeTruthy()
    expect(screen.getByRole('region', { name: /AAPL candlestick chart/ })).toBeTruthy()
  })

  it('shows no lifecycle badge for an active instrument', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" instrumentStatus="ACTIVE" />)
    await screen.findByText(/bars · source/)
    expect(within(sourceList()).queryByText(/Not active/)).toBeNull()
  })

  it('disables the timeframes the source cannot fill and says why, without trying them', async () => {
    h.intradayDays = new Map([['alpaca', 30]])
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars · source/)
    const group = screen.getByRole('group', { name: 'Timeframe for AAPL' })
    const button = (name: string) =>
      within(group).getByRole('button', { name }) as HTMLButtonElement
    expect(button('1m').disabled).toBe(false)
    expect(button('5m').disabled).toBe(false)
    expect(button('15m').disabled).toBe(true)
    expect(button('15m').title).toBe(
      'This source does not provide enough data for 15m history in the selected range.',
    )
    expect(button('15m').getAttribute('aria-description')).toBe(button('15m').title)
    expect(button('1D').disabled).toBe(false)
    const before = h.fetchMarketBars.mock.calls.length
    await userEvent.click(button('15m'))
    expect(h.fetchMarketBars.mock.calls.length).toBe(before)
    expect(button('15m').getAttribute('aria-pressed')).toBe('false')
  })

  it('offers every timeframe when the source has no intraday limit', async () => {
    h.intradayDays = new Map([['alpaca', null]])
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars · source/)
    const group = screen.getByRole('group', { name: 'Timeframe for AAPL' })
    for (const b of within(group).getAllByRole('button')) {
      expect((b as HTMLButtonElement).disabled).toBe(false)
    }
  })

  it('a failed load offers retry, which asks again for the same chart', async () => {
    h.fetchMarketBars.mockRejectedValueOnce(new Error('network down'))
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    const retry = await screen.findByRole('button', { name: 'Retry' })
    expect(screen.getByText(/The data source is not responding right now/)).toBeTruthy()
    h.fetchMarketBars.mockResolvedValue(answer())
    const calls = h.fetchMarketBars.mock.calls.length
    await userEvent.click(retry)
    await screen.findByText(/bars · source/)
    expect(h.fetchMarketBars.mock.calls.length).toBeGreaterThan(calls)
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  })

  it('no source: says so and points to the data sources page', async () => {
    h.fetchMarketBars.mockResolvedValue(
      answer({ source: null, unavailableReason: 'No market data source is configured.', bars: [] }),
    )
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    expect(
      await screen.findByText('No chart data source is configured for this instrument.'),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'View data sources' })).toBeTruthy()
    expect(screen.queryByText('IEX via Alpaca')).toBeNull() // no source is named: none is invented
  })

  it('an overnight closure is not reported as a gap, a real missing interval is', async () => {
    const base = answer()
    const gap = (reason: string) => ({
      startNs: '1700000000000000000',
      endNs: '1700000060000000000',
      reason,
      status: 'OPEN',
    })
    h.fetchMarketBars.mockResolvedValue({
      ...base,
      coverage: { complete: false, covered: [], gaps: [gap('MARKET_CLOSED')] },
    })
    const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars · source/)
    expect(screen.queryByText(/Data gap/)).toBeNull()
    view.unmount()
    h.fetchMarketBars.mockResolvedValue({
      ...base,
      coverage: { complete: false, covered: [], gaps: [gap('WS_DISCONNECT')] },
    })
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    expect(await screen.findByText('Data gap: 1 missing interval')).toBeTruthy()
  })
})

describe('PriceChart live bars (05-B7)', () => {
  const LIVE_START = '1700000060000000000' // one minute after the loaded bar
  const live = (over: Record<string, unknown> = {}, top: Record<string, unknown> = {}) => ({
    type: 'bar',
    instrument_id: 'i1',
    provider_id: 'alpaca',
    feed_id: 'iex',
    quality: 'x',
    event_time_ns: LIVE_START,
    payload: {
      timeframe_seconds: 60,
      bar_start_ns: LIVE_START,
      open: '10.5',
      high: '11',
      low: '10.4',
      close: '10.9',
      volume: '7',
      revision: 1,
      settlement_state: 'PROVISIONAL',
      session_kind: 'REGULAR',
      ...over,
    },
    ...top,
  })
  const minute = () => answer({ timeframeSeconds: 60 })
  const deliver = (event: unknown) => act(() => h.subs.forEach((s) => s.deliver(event)))
  const candleUpdates = () => h.updates.filter((u) => u.kind === 'candlestick')

  async function mounted(props: Record<string, unknown> = {}) {
    h.fetchMarketBars.mockResolvedValue(minute())
    const view = render(
      <PriceChart instrumentId="i1" symbol="AAPL" initialTimeframe="1m" {...props} />,
    )
    await screen.findByText(/bars · source/)
    return view
  }

  it('asks the shared socket for this instrument once and lets go on unmount', async () => {
    const view = await mounted()
    expect(h.subs.map((s) => [s.id, s.channel])).toEqual([['i1', 'bar_1m']])
    view.unmount()
    expect(h.subs).toEqual([])
    expect(h.released).toEqual(['i1'])
  })

  it('moves the subscription with the instrument, never holding two', async () => {
    const view = await mounted()
    view.rerender(<PriceChart instrumentId="i2" symbol="NVDA" initialTimeframe="1m" />)
    expect(h.subs.map((s) => s.id)).toEqual(['i2'])
    expect(h.released).toContain('i1')
  })

  it('does not ask for live data for an instrument that is not active, but still loads history', async () => {
    await mounted({ instrumentStatus: 'DELISTED' })
    expect(h.subs).toEqual([])
    expect(h.fetchMarketBars).toHaveBeenCalled()
    expect(screen.getByText('Live updates are off: this instrument is not active.')).toBeTruthy()
  })

  it('draws a new live bar, with its volume, from the socket event', async () => {
    await mounted()
    deliver(live())
    expect(candleUpdates()).toHaveLength(1)
    expect(candleUpdates()[0]!.historical).toBeUndefined() // a new bar uses the plain update
    expect(candleUpdates()[0]!.data).toMatchObject({ open: 10.5, close: 10.9 })
    expect(h.updates.filter((u) => u.kind === 'histogram')).toHaveLength(1)
    // and the price legend, which showed the newest loaded bar, now shows this one
    await waitFor(() =>
      expect(screen.getByRole('group', { name: 'Price values' }).textContent).toContain('C 10.9'),
    )
  })

  it('applies a higher revision of the same bar and ignores a repeat or an older one', async () => {
    await mounted()
    deliver(live())
    deliver(live())
    deliver(live({ revision: 3, close: '11' }))
    deliver(live({ revision: 2, close: '10.1' }))
    expect(candleUpdates().map((u) => (u.data as { close: number }).close)).toEqual([10.9, 11])
  })

  it('a 1m event never enters a 15m chart (ACC 93)', async () => {
    h.fetchMarketBars.mockResolvedValue(answer({ timeframeSeconds: 900 }))
    render(<PriceChart instrumentId="i1" symbol="AAPL" initialTimeframe="15m" />)
    await screen.findByText(/bars · source/)
    deliver(live())
    expect(candleUpdates()).toHaveLength(0)
    const badge = screen.getByText('Stored data · live on 1m')
    expect(badge.title).toBe(
      'Live updates arrive on the 1m chart. This timeframe shows stored data.',
    )
  })

  it('switching the timeframe after an event keeps the old minute out of the new series', async () => {
    await mounted()
    await userEvent.click(screen.getByRole('button', { name: '15m' }))
    deliver(live())
    expect(candleUpdates()).toHaveLength(0)
  })

  it('ignores another instrument, a quote, a malformed bar, and a session this chart does not show', async () => {
    await mounted()
    deliver(live({}, { instrument_id: 'i2' }))
    deliver(live({}, { type: 'quote' }))
    deliver(live({ close: 'abc' }))
    deliver(live({ session_kind: 'PREMARKET' }))
    expect(candleUpdates()).toHaveLength(0)
    // dropped quietly: the chart is not put into an error state by a bar it never tried to draw
    expect(screen.queryByText(/could not be loaded/)).toBeNull()
    deliver(live({ session_kind: 'REGULAR' }))
    expect(candleUpdates()).toHaveLength(1)
  })

  it('a bar that cannot be drawn faithfully changes nothing', async () => {
    await mounted()
    deliver(live({ close: '9'.repeat(30) }))
    expect(candleUpdates()).toHaveLength(0)
    expect(screen.getByRole('region', { name: /AAPL candlestick chart/ })).toBeTruthy()
  })

  it('an unknown older bar loads the chart again instead of guessing', async () => {
    await mounted()
    const calls = h.fetchMarketBars.mock.calls.length
    deliver(live({ bar_start_ns: '1699999000000000000' }))
    await waitFor(() => expect(h.fetchMarketBars.mock.calls.length).toBeGreaterThan(calls))
    expect(candleUpdates()).toHaveLength(0)
  })

  it('tells the person when the server refused the subscription; history stays', async () => {
    h.socketState = {
      outcome: { status: 'rejected', reason: 'SOURCE_BUDGET_EXHAUSTED' },
      status: 'open',
    }
    await mounted()
    expect(screen.getByText('Live updates are unavailable: SOURCE_BUDGET_EXHAUSTED')).toBeTruthy()
    expect(screen.getByText(/bars · source/)).toBeTruthy()
  })

  it('a reconnect keeps the history on screen and then folds in the latest, once', async () => {
    h.socketState = { outcome: undefined, status: 'reconnecting' }
    const view = await mounted()
    expect(screen.getByText(/Live feed reconnecting/)).toBeTruthy()
    const setDataBefore = h.setData.length
    const calls = h.fetchMarketBars.mock.calls.length
    h.fetchMarketBars.mockResolvedValue(
      answer({
        timeframeSeconds: 60,
        bars: [
          ...answer().bars,
          {
            ...answer().bars[0]!,
            startNs: LIVE_START,
            endNs: '1700000120000000000',
            close: '10.8',
          },
        ],
      }),
    )
    h.socketState = { outcome: undefined, status: 'open' }
    view.rerender(<PriceChart instrumentId="i1" symbol="AAPL" initialTimeframe="1m" />)
    await waitFor(() => expect(h.fetchMarketBars.mock.calls.length).toBe(calls + 1))
    await waitFor(() => expect(candleUpdates()).toHaveLength(1))
    expect(h.setData.length).toBe(setDataBefore) // nothing was replaced
    expect(screen.queryByText(/Live feed reconnecting/)).toBeNull()
  })

  it('does not catch up on the first connection, only after a reconnect', async () => {
    h.socketState = { outcome: undefined, status: 'connecting' }
    const view = await mounted()
    const calls = h.fetchMarketBars.mock.calls.length
    h.socketState = { outcome: undefined, status: 'open' }
    view.rerender(<PriceChart instrumentId="i1" symbol="AAPL" initialTimeframe="1m" />)
    await act(async () => undefined)
    expect(h.fetchMarketBars.mock.calls.length).toBe(calls)
  })

  it('offers Go to latest only while looking at history, and it returns to the newest bar', async () => {
    await mounted()
    expect(screen.queryByRole('button', { name: 'Go to latest' })).toBeNull()
    h.visibleRange = { from: 1_699_000_000, to: 1_699_100_000 }
    h.inRange = { barsBefore: 500, barsAfter: 120 }
    act(() => h.rangeListeners.forEach((l) => l({ from: 0, to: 1 })))
    const button = await screen.findByRole('button', { name: 'Go to latest' })
    h.inRange = { barsBefore: 500, barsAfter: 0 }
    await userEvent.click(button)
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Go to latest' })).toBeNull())
  })
})

describe('PriceChart accessibility layer (05-B8)', () => {
  const region = (): HTMLElement => screen.getByRole('region', { name: /AAPL candlestick chart/ })

  async function mounted(props: Record<string, unknown> = {}) {
    h.fetchMarketBars.mockResolvedValue(answer())
    const view = render(<PriceChart instrumentId="i1" symbol="AAPL" {...props} />)
    await screen.findByText(/\d bars · source/)
    return view
  }

  it('is a focusable region named for the instrument and the timeframe', async () => {
    await mounted()
    expect(region().getAttribute('aria-label')).toBe('AAPL candlestick chart, daily')
    expect(region().tabIndex).toBe(0)
    await userEvent.click(screen.getByRole('button', { name: '1h' }))
    await waitFor(() =>
      expect(region().getAttribute('aria-label')).toBe('AAPL candlestick chart, 1 hour'),
    )
  })

  it('is described by a text summary and the keyboard instructions', async () => {
    await mounted()
    const description = document.getElementById(region().getAttribute('aria-describedby') ?? '')
    expect(description).not.toBeNull()
    const text = description!.textContent ?? ''
    expect(text).toContain('AAPL, daily chart.')
    expect(text).toContain('Latest close 10.50.')
    expect(text).toContain('Source: IEX via Alpaca.')
    expect(text).toContain('No known data gaps in the loaded range.')
    expect(text).toContain('Use Left and Right to move between bars')
    expect(description!.className).toContain('sr-only') // for assistive technology, not for the eye
  })

  it('says how many real gaps there are, not the closed hours', async () => {
    const gap = (reason: string) => ({
      startNs: '1700000000000000000',
      endNs: '1700000060000000000',
      reason,
      status: 'OPEN',
    })
    h.fetchMarketBars.mockResolvedValue({
      ...answer(),
      coverage: {
        complete: false,
        covered: [],
        gaps: [gap('MARKET_CLOSED'), gap('WS_DISCONNECT'), gap('SOURCE_MISSING')],
      },
    })
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars · source/)
    const description = document.getElementById(region().getAttribute('aria-describedby') ?? '')
    expect(description!.textContent).toContain('Known data gaps: 2.')
  })

  it('reads the bar the arrow keys land on through a polite live region, and marks it on the chart', async () => {
    await mounted()
    region().focus()
    const live = screen
      .getAllByRole('status')
      .find((n) => n.getAttribute('aria-live') === 'polite')!
    expect(live.textContent).toBe('')
    await userEvent.keyboard('{ArrowLeft}')
    expect(live.textContent).toContain('open 10.00, high 11.00, low 9.00, close 10.50, volume 100')
    expect(h.crosshairPositions.at(-1)).toEqual([10.5, 1_700_000_000, expect.anything()])
  })

  it('puts the indicator values in the textual summary and in the reading of each bar (M6.274)', async () => {
    h.layoutInstances = [
      {
        instanceId: 'e1',
        indicatorId: 'ema',
        parameters: { length: 20 },
        visible: true,
        style: {},
      },
    ]
    h.calculation = {
      data: {
        instrument_id: 'i1',
        timeframe: '1D',
        series: [series('e1', 'ema')],
        unavailable_reason: null,
      },
      isFetching: false,
      isError: false,
    }
    await mounted()
    const description = document.getElementById(region().getAttribute('aria-describedby') ?? '')
    // the newest defined value, in words, beside the price summary
    await waitFor(() => expect(description!.textContent).toContain('Indicators: EMA (20) 11.00.'))
    region().focus()
    const live = screen
      .getAllByRole('status')
      .find((n) => n.getAttribute('aria-live') === 'polite')!
    await userEvent.keyboard('{Enter}') // before any bar was moved to: the whole summary
    expect(live.textContent).toContain('Indicators: EMA (20) 11.00.')
    await userEvent.keyboard('{ArrowLeft}')
    // the bar the key landed on is read with the value the indicator had AT that bar
    expect(live.textContent).toContain('volume 100. Indicators: EMA (20) 10.00.')
  })

  describe('no stale data (M6.244, M6.245)', () => {
    const chooseEma = () => {
      h.layoutInstances = [
        {
          instanceId: 'e1',
          indicatorId: 'ema',
          parameters: { length: 20 },
          visible: true,
          style: {},
        },
      ]
      h.calculation = {
        data: {
          instrument_id: 'i1',
          timeframe: '1D',
          series: [series('e1', 'ema')],
          unavailable_reason: null,
        },
        isFetching: false,
        isError: false,
      }
    }
    const descriptionText = () =>
      document.getElementById(region().getAttribute('aria-describedby') ?? '')!.textContent ?? ''

    it("never draws another instrument's calculation that the query kept while loading", async () => {
      chooseEma()
      const view = await mounted()
      await waitFor(() => expect(descriptionText()).toContain('Indicators: EMA (20)'))
      h.addedSeries.length = 0
      // the query still holds the answer for i1 (placeholder data) while i2's is on its way
      h.fetchMarketBars.mockResolvedValue(answer({ instrumentId: 'i2' }))
      view.rerender(<PriceChart instrumentId="i2" symbol="NVDA" />)
      const nvda = await screen.findByRole('region', { name: /NVDA candlestick chart/ })
      const text = document.getElementById(nvda.getAttribute('aria-describedby') ?? '')!.textContent
      expect(text).toContain('NVDA')
      expect(text).not.toContain('Indicators:')
      expect(h.addedSeries).toEqual([])
    })

    it('keeps the chosen indicators when the instrument or the timeframe changes and calculates them again', async () => {
      chooseEma()
      const view = await mounted()
      await waitFor(() => expect(h.calcParams.at(-1)).toMatchObject({ instrumentId: 'i1' }))
      await userEvent.click(screen.getByRole('button', { name: '1h' }))
      await waitFor(() =>
        expect(h.calcParams.at(-1)).toMatchObject({
          instrumentId: 'i1',
          timeframe: '1h',
          indicators: [{ instance_id: 'e1', indicator_id: 'ema', parameters: { length: 20 } }],
        }),
      )
      h.fetchMarketBars.mockResolvedValue(answer({ instrumentId: 'i2' }))
      view.rerender(<PriceChart instrumentId="i2" symbol="NVDA" />)
      await waitFor(() =>
        expect(h.calcParams.at(-1)).toMatchObject({
          instrumentId: 'i2',
          indicators: [{ instance_id: 'e1', indicator_id: 'ema', parameters: { length: 20 } }],
        }),
      )
      expect(screen.getByRole('list', { name: 'Indicators on the chart' }).textContent).toContain(
        'EMA',
      )
    })

    it('a longer calculation arriving after older bars were loaded never moves the viewport (M6.265)', async () => {
      chooseEma()
      const view = await mounted()
      await waitFor(() => expect(descriptionText()).toContain('Indicators: EMA (20)'))
      const moved = h.logicalSet.length
      const resets = h.resets
      const plotted = h.addedSeries.length
      // the calculation is requested again over the longer span and its answer has more points
      const longer = series('e1', 'ema')
      longer.points = [{ time_ns: '1699913600000000000', values: { value: 9 } }, ...longer.points]
      h.calculation = {
        data: {
          instrument_id: 'i1',
          timeframe: '1D',
          series: [longer],
          unavailable_reason: null,
        },
        isFetching: false,
        isError: false,
      }
      view.rerender(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await waitFor(() => expect(descriptionText()).toContain('Indicators: EMA (20)'))
      expect(h.logicalSet).toHaveLength(moved) // no new visible range was set
      expect(h.resets).toBe(resets) // and the view was not reset
      expect(h.addedSeries.length).toBe(plotted) // the same line was updated, not drawn anew
    })

    it("does not show another instrument's reason for having no indicators", async () => {
      chooseEma()
      h.calculation = {
        data: {
          instrument_id: 'i1',
          timeframe: '1D',
          series: [],
          unavailable_reason: 'No stored market data for AAPL.',
        },
        isFetching: false,
        isError: false,
      }
      const view = await mounted()
      await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
      expect(await screen.findByText('No stored market data for AAPL.')).toBeTruthy()
      h.fetchMarketBars.mockResolvedValue(answer({ instrumentId: 'i2' }))
      view.rerender(<PriceChart instrumentId="i2" symbol="NVDA" />)
      await screen.findByRole('region', { name: /NVDA candlestick chart/ })
      expect(screen.queryByText('No stored market data for AAPL.')).toBeNull()
    })

    it("never draws another timeframe's calculation that the query kept while loading", async () => {
      chooseEma()
      await mounted()
      await waitFor(() => expect(descriptionText()).toContain('Indicators: EMA (20)'))
      await userEvent.click(screen.getByRole('button', { name: '1h' }))
      await waitFor(() => expect(h.calcParams.at(-1)).toMatchObject({ timeframe: '1h' }))
      expect(descriptionText()).not.toContain('Indicators:')
    })

    it('draws it again when the calculation of this instrument and timeframe arrives', async () => {
      chooseEma()
      await mounted()
      await userEvent.click(screen.getByRole('button', { name: '1h' }))
      await waitFor(() => expect(h.calcParams.at(-1)).toMatchObject({ timeframe: '1h' }))
      h.calculation = {
        data: {
          instrument_id: 'i1',
          timeframe: '1h',
          series: [series('e1', 'ema')],
          unavailable_reason: null,
        },
        isFetching: false,
        isError: false,
      }
      await userEvent.click(screen.getByRole('button', { name: '1D' }))
      await userEvent.click(screen.getByRole('button', { name: '1h' }))
      await waitFor(() => expect(descriptionText()).toContain('Indicators: EMA (20)'))
    })
  })

  it('has no indicator sentence when no indicator is chosen', async () => {
    await mounted()
    const description = document.getElementById(region().getAttribute('aria-describedby') ?? '')
    expect(description!.textContent).not.toContain('Indicators:')
  })

  it('takes the keyboard marker off the chart when focus leaves it', async () => {
    await mounted()
    region().focus()
    await userEvent.keyboard('{ArrowLeft}')
    expect(h.crosshairPositions).toHaveLength(1)
    const before = h.crosshairCleared
    await userEvent.tab()
    expect(h.crosshairCleared).toBeGreaterThan(before)
  })

  it('zooms with plus and minus by changing the visible range', async () => {
    await mounted()
    h.logicalRange = { from: 0, to: 100 }
    region().focus()
    await userEvent.keyboard('+')
    expect(h.logicalSet.at(-1)).toEqual({ from: 10, to: 90 })
    const live = screen
      .getAllByRole('status')
      .find((n) => n.getAttribute('aria-live') === 'polite')!
    expect(live.textContent).toBe('Zoomed in')
  })

  it('does not trap the keyboard: Tab leaves the chart region', async () => {
    await mounted()
    region().focus()
    expect(fireEvent.keyDown(region(), { key: 'Tab' })).toBe(true)
    await userEvent.tab()
    expect(document.activeElement).not.toBe(region())
    expect(region().contains(document.activeElement)).toBe(false)
  })

  it('has a visible focus ring', async () => {
    await mounted()
    expect(region().className).toContain('focus-visible:outline-2')
  })

  it('a live bar changes nothing that is spoken', async () => {
    h.fetchMarketBars.mockResolvedValue(answer({ timeframeSeconds: 60 }))
    render(<PriceChart instrumentId="i1" symbol="AAPL" initialTimeframe="1m" />)
    await screen.findByText(/\d bars · source/)
    const live = screen
      .getAllByRole('status')
      .find((n) => n.getAttribute('aria-live') === 'polite')!
    act(() =>
      h.subs.forEach((s) =>
        s.deliver({
          type: 'bar',
          instrument_id: 'i1',
          provider_id: 'alpaca',
          feed_id: 'iex',
          quality: 'x',
          event_time_ns: '1700000060000000000',
          payload: {
            timeframe_seconds: 60,
            bar_start_ns: '1700000060000000000',
            open: '10.5',
            high: '11',
            low: '10.4',
            close: '10.9',
            volume: '7',
            revision: 1,
            settlement_state: 'PROVISIONAL',
            session_kind: 'REGULAR',
          },
        }),
      ),
    )
    expect(h.updates.length).toBeGreaterThan(0)
    expect(live.textContent).toBe('') // streaming updates are never read out
  })

  it('turns touch inertia off when the person asks for less motion', async () => {
    const original = window.matchMedia
    window.matchMedia = ((query: string) => ({
      matches: query === '(prefers-reduced-motion: reduce)',
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })) as unknown as typeof window.matchMedia
    try {
      await mounted()
      await waitFor(() => expect(h.chartApplied.some((o) => 'kineticScroll' in o)).toBe(true))
      expect(h.chartApplied.filter((o) => 'kineticScroll' in o).at(-1)).toEqual({
        kineticScroll: { touch: false, mouse: false },
      })
    } finally {
      window.matchMedia = original
    }
  })

  it('keeps touch inertia when motion is not reduced', async () => {
    await mounted()
    await waitFor(() => expect(h.chartApplied.some((o) => 'kineticScroll' in o)).toBe(true))
    expect(h.chartApplied.filter((o) => 'kineticScroll' in o).at(-1)).toEqual({
      kineticScroll: { touch: true, mouse: false },
    })
  })
})

describe('PriceChart theme change (05-B18)', () => {
  afterEach(() => document.documentElement.removeAttribute('data-theme'))

  it('restyles the same chart: no new chart, the scale mode and the view stay', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars · source/)
    await userEvent.click(screen.getByRole('button', { name: 'Log' }))
    const scaleModes = () => h.scaleApplied.filter((o) => 'mode' in o).length
    const created = h.created
    const modes = scaleModes()
    const resetsBefore = h.resets
    const styled = h.chartApplied.filter((o) => 'layout' in o).length
    await act(async () => {
      document.documentElement.setAttribute('data-theme', 'light')
      await Promise.resolve()
    })
    await waitFor(() =>
      expect(h.chartApplied.filter((o) => 'layout' in o).length).toBeGreaterThan(styled),
    )
    expect(h.created).toBe(created)
    expect(h.removed).toBe(0)
    expect(scaleModes()).toBe(modes) // the scale was not touched
    expect(h.resets).toBe(resetsBefore) // and the view was not reset
    expect(screen.getByRole('button', { name: 'Log' }).getAttribute('aria-pressed')).toBe('true')
  })
})

describe('PriceChart volume on a phone (05-B10, M5.92)', () => {
  beforeEach(() => clearChartPreferences())

  const phone = (): (() => void) => {
    const original = window.matchMedia
    window.matchMedia = ((query: string) => ({
      matches: query.includes('max-width: 639px'),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })) as unknown as typeof window.matchMedia
    return () => {
      window.matchMedia = original
    }
  }
  const volumeSeries = () =>
    h.addedSeries.find((s) => s.kind === 'histogram' && s.options.priceScaleId === 'volume')

  it('starts without the volume strip until the person asks for it', async () => {
    // other choices were stored, but none about volume
    saveChartPreferencesRaw({ version: 1, scaleMode: 'LOG' })
    const restore = phone()
    try {
      h.fetchMarketBars.mockResolvedValue(answer())
      render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars · source/)
      expect(screen.getByRole('button', { name: 'Volume' }).getAttribute('aria-pressed')).toBe(
        'false',
      )
      await waitFor(() => expect(volumeSeries()?.options.visible).toBe(false))
      await userEvent.click(screen.getByRole('button', { name: 'Volume' }))
      expect(volumeSeries()?.options.visible).toBe(true)
      expect((loadChartPreferencesRaw() as { showVolume?: boolean }).showVolume).toBe(true)
    } finally {
      restore()
    }
  })

  it('a stored choice to see volume is kept on a phone', async () => {
    saveChartPreferencesRaw({ version: 1, showVolume: true })
    const restore = phone()
    try {
      h.fetchMarketBars.mockResolvedValue(answer())
      render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars · source/)
      expect(screen.getByRole('button', { name: 'Volume' }).getAttribute('aria-pressed')).toBe(
        'true',
      )
    } finally {
      restore()
    }
  })

  it('a stored choice to hide it is kept on a desktop, and with no choice the desktop shows it', async () => {
    saveChartPreferencesRaw({ version: 1, showVolume: false })
    h.fetchMarketBars.mockResolvedValue(answer())
    const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars · source/)
    expect(screen.getByRole('button', { name: 'Volume' }).getAttribute('aria-pressed')).toBe(
      'false',
    )
    view.unmount()
    clearChartPreferences()
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/\d bars · source/)
    expect(screen.getByRole('button', { name: 'Volume' }).getAttribute('aria-pressed')).toBe('true')
  })
})

describe('PriceChart save image (05-03)', () => {
  it('asks the chart for its picture and saves it on this device', async () => {
    const saved: string[] = []
    const original = HTMLCanvasElement.prototype.toBlob
    HTMLCanvasElement.prototype.toBlob = function (callback: BlobCallback) {
      callback(new Blob(['png']))
    }
    const create = URL.createObjectURL
    URL.createObjectURL = () => 'blob:local/1'
    URL.revokeObjectURL = () => undefined
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved.push(this.download)
    })
    try {
      h.fetchMarketBars.mockResolvedValue(answer())
      render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/\d bars · source/)
      await userEvent.click(screen.getByRole('button', { name: 'Save image' }))
      await waitFor(() => expect(saved).toHaveLength(1))
      expect(h.shots).toBe(1)
      expect(saved[0]).toMatch(/^AAPL-1D-\d{8}-\d{4}\.png$/)
    } finally {
      HTMLCanvasElement.prototype.toBlob = original
      URL.createObjectURL = create
      click.mockRestore()
    }
  })
})
