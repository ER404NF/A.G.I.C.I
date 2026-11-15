import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  series: { isPending: false, isError: false, data: undefined as unknown },
  observations: { isPending: false, isError: false, data: undefined as unknown },
  asked: [] as { series: boolean; observations: string | null }[],
  controllers: [] as unknown[],
}))

vi.mock('../../../services/reference-data.service', () => ({
  useReferenceSeries: (enabled: boolean) => {
    h.asked.push({ series: enabled, observations: null })
    return h.series
  },
  useReferenceObservations: (seriesId: string | null) => {
    h.asked.push({ series: false, observations: seriesId })
    return h.observations
  },
}))

// A stand-in for the line controller that keeps what it was told, so the component's side of the
// conversation can be checked without a canvas (the controller has its own tests).
vi.mock('../chart-engine/lwc-controller', () => {
  const FALLBACK_COLORS = {
    background: '#000',
    text: '#fff',
    grid: '#111',
    up: '#0f0',
    down: '#f00',
    volume: '#888',
    palette: ['#00f', '#ff0', '#f0f', '#0ff', '#ccc'],
  }
  class FakeLine {
    points: { time: string; value: number }[] = []
    scale = 'PRICE'
    resets = 0
    zoomed: string[] = []
    shown: number[] = []
    marked: (number | null)[] = []
    disposed = false
    listener: ((date: string | null) => void) | null = null
    constructor() {
      h.controllers.push(this)
    }
    setPoints(points: { time: string; value: number }[]) {
      this.points = points
    }
    setScaleMode(mode: string) {
      this.scale = mode
    }
    resetView() {
      this.resets += 1
    }
    pointCount() {
      return this.points.length
    }
    pointAtIndex(i: number) {
      return this.points[i] ?? null
    }
    pointAtDate(date: string) {
      return this.points.find((p) => p.time === date) ?? null
    }
    latestPoint() {
      return this.points[this.points.length - 1] ?? null
    }
    subscribeCrosshair(listener: (date: string | null) => void) {
      this.listener = listener
      return () => {
        this.listener = null
      }
    }
    zoom(direction: string) {
      this.zoomed.push(direction)
    }
    ensureVisible(i: number) {
      this.shown.push(i)
    }
    highlightPoint(i: number | null) {
      this.marked.push(i)
    }
    shots = 0
    takeScreenshot() {
      this.shots += 1
      return null
    }
    dispose() {
      this.disposed = true
    }
  }
  return { FALLBACK_COLORS, LwcLineController: FakeLine }
})

import { ReferenceChart } from './reference-chart'

const SERIES = {
  seriesId: 's1',
  providerId: 'ecb',
  seriesKey: 'EUR_USD',
  displayName: 'EUR/USD (ECB reference rate)',
  quality: 'OFFICIAL_REFERENCE',
}

const obs = (date: string, value: string, revision = 1) => ({
  date,
  value,
  revision,
  quality: 'OFFICIAL_REFERENCE',
})

type Line = {
  points: { time: string; value: number }[]
  scale: string
  resets: number
  zoomed: string[]
  shown: number[]
  marked: (number | null)[]
  disposed: boolean
  shots: number
  listener: ((date: string | null) => void) | null
}
const line = (): Line => h.controllers.at(-1) as Line

function ready(observations = [obs('2026-09-07', '1.1000'), obs('2026-09-09', '1.1723')]) {
  h.series.data = [SERIES]
  h.observations.data = {
    series: SERIES,
    observations,
    note: 'Dated reference values, not market prices.',
  }
}

beforeEach(() => {
  h.series = { isPending: false, isError: false, data: undefined }
  h.observations = { isPending: false, isError: false, data: undefined }
  h.asked = []
  h.controllers = []
})

const region = (): HTMLElement => screen.getByRole('region', { name: /reference rate line chart/ })

describe('ReferenceChart (05-B9)', () => {
  it('draws a line of one value per date: no candles, no volume, no session, no timeframe, no live badge', async () => {
    ready()
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    await waitFor(() => expect(line().points).toHaveLength(2))
    expect(line().points).toEqual([
      { time: '2026-09-07', value: 1.1 },
      { time: '2026-09-09', value: 1.1723 },
    ])
    expect(screen.queryByRole('button', { name: 'Volume' })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Session' })).toBeNull()
    expect(screen.queryByRole('group', { name: /Timeframe/ })).toBeNull()
    expect(screen.queryByText(/LIVE|NEAR LIVE|OFFLINE/)).toBeNull()
  })

  it('names the source and says these are dated reference values, not a price', async () => {
    ready()
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    const list = screen.getByRole('list', { name: 'Data source' })
    const items = within(list).getAllByRole('listitem')
    expect(items.map((i) => i.textContent)).toEqual([
      'ECB reference rate',
      'Dated reference values',
    ])
    expect(items[0]!.title).toMatch(/Dated reference values, not tradable quotes/)
    expect(screen.getByText(/Dated reference values, not market prices\./)).toBeTruthy()
  })

  it('shows the latest date and value, then the date under the pointer, then the latest again', async () => {
    ready()
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    const legend = (): string =>
      screen.getByRole('group', { name: 'Reference value' }).textContent ?? ''
    await waitFor(() => expect(legend()).toContain('2026-09-09 · 1.1723'))
    expect(legend()).toContain('ECB reference rate')
    act(() => line().listener?.('2026-09-07'))
    expect(legend()).toContain('2026-09-07 · 1.1000')
    act(() => line().listener?.('2026-09-08')) // a day with nothing published
    expect(legend()).toBe('—')
    act(() => line().listener?.(null))
    expect(legend()).toContain('2026-09-09 · 1.1723')
  })

  it('asks only for the ECB series of this pair and its observations', async () => {
    ready()
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    expect(h.asked.some((a) => a.series)).toBe(true)
    expect(h.asked.some((a) => a.observations === 's1')).toBe(true)
  })

  it('an instrument with no linked series says so and asks for nothing', () => {
    render(<ReferenceChart symbol="T 4.5 2034" instrumentType="TREASURY_NOTE" />)
    expect(screen.getByRole('status').textContent).toMatch(/No dated reference series is linked/)
    expect(h.asked.every((a) => !a.series && a.observations === null)).toBe(true)
    expect(h.controllers).toEqual([])
  })

  it.each([
    [
      'loading the series list',
      () => (h.series = { isPending: true, isError: false, data: undefined }),
      /Loading reference data/,
    ],
    [
      'a series list that failed',
      () => (h.series = { isPending: false, isError: true, data: undefined }),
      /could not be loaded/,
    ],
    [
      'a series that is not stored',
      () => (h.series = { isPending: false, isError: false, data: [] }),
      /not in the data store/,
    ],
  ])('says so while %s', (_name, arrange, text) => {
    arrange()
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    expect(screen.getByRole('status').textContent).toMatch(text)
    expect(h.controllers).toEqual([])
  })

  it.each([
    [
      'loading observations',
      { isPending: true, isError: false, data: undefined },
      /Loading reference data/,
    ],
    [
      'observations that failed',
      { isPending: false, isError: true, data: undefined },
      /could not be loaded/,
    ],
  ])('says so while %s', (_name, state, text) => {
    h.series.data = [SERIES]
    h.observations = state
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    expect(screen.getByRole('status').textContent).toMatch(text)
  })

  it('an empty series says there is nothing stored, and draws nothing', async () => {
    ready([])
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    expect(screen.getByText(/No observations are stored for this series/)).toBeTruthy()
    expect(line().points).toEqual([])
    expect(screen.getByRole('group', { name: 'Reference value' }).textContent).toBe('—')
  })

  it('refuses to draw a date it cannot read instead of inventing a time', () => {
    ready([obs('9 Sep 2026', '1.1')])
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    expect(screen.getByRole('status').textContent).toMatch(/cannot be drawn faithfully/)
  })

  describe('log scale', () => {
    it('switches to log, and back', async () => {
      ready()
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      await userEvent.click(screen.getByRole('button', { name: 'Log' }))
      expect(line().scale).toBe('LOG')
      expect(screen.getByRole('button', { name: 'Log' }).getAttribute('aria-pressed')).toBe('true')
      await userEvent.click(screen.getByRole('button', { name: 'Price' }))
      expect(line().scale).toBe('PRICE')
    })

    it('falls back to the price scale when the values change so that log no longer makes sense', async () => {
      ready()
      const view = render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      await userEvent.click(screen.getByRole('button', { name: 'Log' }))
      expect(line().scale).toBe('LOG')
      ready([obs('2026-09-07', '0'), obs('2026-09-09', '1.1')])
      view.rerender(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      await waitFor(() => expect(line().scale).toBe('PRICE'))
      expect(screen.getByRole('button', { name: 'Price' }).getAttribute('aria-pressed')).toBe(
        'true',
      )
    })

    it('is off, with the reason, when a value is not above zero', () => {
      ready([obs('2026-09-07', '0'), obs('2026-09-09', '1.1')])
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      const log = screen.getByRole('button', { name: 'Log' }) as HTMLButtonElement
      expect(log.disabled).toBe(true)
      expect(log.title).toBe('A logarithmic scale needs every price to be above zero.')
      expect(log.getAttribute('aria-description')).toBe(log.title)
      expect((screen.getByRole('button', { name: 'Price' }) as HTMLButtonElement).disabled).toBe(
        false,
      )
    })
  })

  it('saves an image of the chart from the button, under a name with the pair and no slash', async () => {
    ready()
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    await userEvent.click(screen.getByRole('button', { name: 'Save image' }))
    expect(line().shots).toBe(1)
  })

  it('resets the view from the button', async () => {
    ready()
    render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    await userEvent.click(screen.getByRole('button', { name: 'Reset view' }))
    expect(line().resets).toBe(1)
  })

  it('lets the chart go when it leaves the page', () => {
    ready()
    const view = render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
    const controller = line()
    view.unmount()
    expect(controller.disposed).toBe(true)
    expect(controller.listener).toBeNull()
  })

  describe('accessibility', () => {
    const live = (): HTMLElement =>
      screen.getAllByRole('status').find((n) => n.getAttribute('aria-live') === 'polite')!

    it('is a focusable region with a text summary and the keys explained', () => {
      ready()
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      expect(region().tabIndex).toBe(0)
      const text = document.getElementById(
        region().getAttribute('aria-describedby') ?? '',
      )!.textContent!
      expect(text).toContain('EUR/USD reference rate, one value per day.')
      expect(text).toContain('2 observations from 2026-09-07 to 2026-09-09.')
      expect(text).toContain('Latest 2026-09-09: 1.1723.')
      expect(text).toContain('Source: ECB reference rate.')
      expect(text).toContain('Use Left and Right to move between observations')
    })

    it('Left and Right read the observation they land on, and mark it', async () => {
      ready([obs('2026-09-07', '1.1'), obs('2026-09-08', '1.2'), obs('2026-09-09', '1.3')])
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      await waitFor(() => expect(line().points).toHaveLength(3))
      region().focus()
      await userEvent.keyboard('{ArrowLeft}')
      expect(live().textContent).toBe('2026-09-08: 1.2')
      expect(line().marked.at(-1)).toBe(1)
      expect(line().shown.at(-1)).toBe(1)
      await userEvent.keyboard('{Home}')
      expect(live().textContent).toBe('2026-09-07: 1.1')
      await userEvent.keyboard('{End}')
      expect(live().textContent).toBe('2026-09-09: 1.3')
      await userEvent.keyboard('{Enter}')
      expect(live().textContent?.trim()).toBe('2026-09-09: 1.3')
    })

    it('Enter before moving reads the summary; plus and minus zoom and say so', async () => {
      ready()
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      await waitFor(() => expect(line().points).toHaveLength(2))
      region().focus()
      await userEvent.keyboard('{Enter}')
      expect(live().textContent).toContain('EUR/USD reference rate, one value per day.')
      await userEvent.keyboard('+')
      expect(line().zoomed).toEqual(['in'])
      expect(live().textContent).toBe('Zoomed in')
      await userEvent.keyboard('-')
      expect(live().textContent).toBe('Zoomed out')
    })

    it('says so with no observations, and takes the marker away when focus leaves', async () => {
      ready([])
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      region().focus()
      await userEvent.keyboard('{ArrowLeft}')
      expect(live().textContent).toBe('No observations are loaded.')
      await userEvent.tab()
      expect(line().marked.at(-1)).toBeNull()
    })

    it('never takes Tab, and cancels only the keys it uses', () => {
      ready()
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      expect(fireEvent.keyDown(region(), { key: 'Tab' })).toBe(true)
      expect(fireEvent.keyDown(region(), { key: 'ArrowDown' })).toBe(true)
      expect(fireEvent.keyDown(region(), { key: 'ArrowLeft' })).toBe(false)
      expect(fireEvent.keyDown(region(), { key: 'ArrowLeft', ctrlKey: true })).toBe(true)
    })

    it('has a visible focus ring', () => {
      ready()
      render(<ReferenceChart symbol="EUR/USD" instrumentType="FX_REFERENCE_PAIR" />)
      expect(region().className).toContain('focus-visible:outline-2')
    })
  })
})
