import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode, useSyncExternalStore } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MarketBarsResult } from '../../../services/market-data.service'
import { getAiChartContext, setAiChartContext } from '../../ai/chart-context'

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
  layoutInstances: [] as FakeInstance[],
  layoutListeners: new Set<() => void>(),
  crosshair: [] as ((param: unknown) => void)[],
  chartElement: document.createElement('div'),
  chartEvents: undefined as unknown,
  markerSets: [] as unknown[][],
  rangeListeners: [] as ((range: { from: number; to: number }) => void)[],
  visibleRange: null as { from: number; to: number } | null,
  inRange: null as { barsBefore: number; barsAfter: number } | null,
}))

vi.mock('../../../services/events.service', () => ({
  useChartEvents: () => ({ data: h.chartEvents }),
  // the price-response sections are closed, so nothing is asked for
  useEventOutcomes: () => ({ isPending: true, isError: false, isSuccess: false }),
}))

vi.mock('../../../services/indicators.service', () => ({
  useIndicatorRegistry: () => ({ data: { indicators: h.registry } }),
  useIndicatorCalculation: (params: unknown) => {
    h.calcParams.push(params)
    return h.calculation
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

// the drawing tools have their own tests; here they would need a QueryClient and the drawings API
vi.mock('../../drawings/components/drawing-layer', () => ({ DrawingLayer: () => null }))

vi.mock('../../../services/market-data.service', () => ({
  fetchMarketBars: h.fetchMarketBars,
}))

vi.mock('lightweight-charts', () => ({
  ColorType: { Solid: 'solid' },
  CrosshairMode: { Normal: 0 },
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
          update: () => undefined,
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
      priceScale: () => ({ applyOptions: () => undefined }),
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

type Request = { indicators: { instance_id: string; indicator_id: string; parameters: object }[] }
const lastRequest = (): Request => h.calcParams.at(-1) as Request

beforeEach(() => {
  h.addedSeries.length = 0
  h.removedSeries = 0
  h.calcParams.length = 0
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
  setAiChartContext(null)
})

describe('PriceChart', () => {
  it('loads the daily chart, shows the bar count and names the server-chosen source', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    expect(await screen.findByText(/1 bars · source alpaca \(real_time\)/)).toBeTruthy()
    expect(h.fetchMarketBars.mock.calls[0]?.[0]).toMatchObject({
      instrumentId: 'i1',
      timeframeSeconds: 86_400,
      sessionPolicy: 'REGULAR_ONLY',
    })
    expect(screen.getByRole('group', { name: 'Price chart for AAPL, 1D candles' })).toBeTruthy()
    expect(h.setData.length).toBeGreaterThan(0)
  })

  it('says so plainly when the server has no data, instead of drawing anything', async () => {
    h.fetchMarketBars.mockResolvedValue(
      answer({ bars: [], source: null, unavailableReason: 'NO_STORED_DATA' }),
    )
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    expect(
      await screen.findByText(
        'No stored market data exists for this instrument and timeframe yet.',
      ),
    ).toBeTruthy()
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
    await screen.findByText(/bars/)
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
    await screen.findByText(/bars/)
    view.unmount()
    expect(h.removed).toBe(1)
  })

  describe('lifecycle (M5.239 items 18-25, 182)', () => {
    it('Strict Mode leaves exactly one live chart and the same listeners as a normal mount', async () => {
      h.fetchMarketBars.mockResolvedValue(answer())
      const plain = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/bars/)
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
      await screen.findByText(/bars/)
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
      await screen.findByText(/bars/)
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
    await screen.findByText(/bars/)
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
      data: { series: [series(id, 'ema')], unavailable_reason: null },
      isFetching: false,
      isError: false,
    }
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Relative Strength Index' }))
    await waitFor(() =>
      expect(h.addedSeries.some((a) => a.kind === 'line' && a.pane === 0)).toBe(true),
    )
  })

  it('an oscillator gets its own pane with a bounded 0-100 range', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Relative Strength Index' }))
    const id = lastRequest().indicators[0]!.instance_id
    h.calculation = {
      data: { series: [series(id, 'rsi')], unavailable_reason: null },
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
      await screen.findByText(/bars/)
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
      await screen.findByText(/bars/)
      await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
      await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
      const id = lastRequest().indicators[0]!.instance_id
      h.calculation = {
        data: { series: [series(id, 'ema')], unavailable_reason: null },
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
      await screen.findByText(/bars/)
      expect(screen.queryByRole('group', { name: 'Indicator values' })).toBeNull()
      expect(view.container.querySelector('.min-h-5')).toBeNull() // no empty strip either
    })

    it('holds its line open, silently, while a chosen indicator is still calculating', async () => {
      h.fetchMarketBars.mockResolvedValue(answer())
      const view = render(<PriceChart instrumentId="i1" symbol="AAPL" />)
      await screen.findByText(/bars/)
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
      crosshairAt(1_700_000_000)
      crosshairAt(1_700_086_400)
      expect(h.crosshair).toHaveLength(1) // one shared crosshair, not a listener per update
    })
  })

  it('says why indicators cannot be drawn instead of hiding them', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    h.calculation = {
      data: { series: [], unavailable_reason: 'No stored market data for this instrument.' },
      isFetching: false,
      isError: false,
    }
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    expect(await screen.findByText('No stored market data for this instrument.')).toBeTruthy()
  })

  it('removing an indicator takes it off the list', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove EMA (20)' }))
    expect(screen.queryByText('EMA (20)')).toBeNull()
  })

  it('reordering moves an indicator relative to its siblings (M6.190)', async () => {
    h.fetchMarketBars.mockResolvedValue(answer())
    render(<PriceChart instrumentId="i1" symbol="AAPL" />)
    await screen.findByText(/bars/)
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
    await screen.findByText(/bars/)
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
    await screen.findByText(/bars/)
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
    await screen.findByText(/bars/)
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
    await screen.findByText(/bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    const id = lastRequest().indicators[0]!.instance_id
    h.calculation = {
      data: { series: [series(id, 'ema')], unavailable_reason: null },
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
    await screen.findByText(/bars/)
    await userEvent.click(screen.getByRole('button', { name: 'Indicators' }))
    await userEvent.click(screen.getByRole('button', { name: 'Exponential Moving Average' }))
    const id = lastRequest().indicators[0]!.instance_id
    h.calculation = {
      data: { series: [series(id, 'ema')], unavailable_reason: null },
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
    await screen.findByText(/bars/)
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
    await screen.findByText(/bars/)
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
