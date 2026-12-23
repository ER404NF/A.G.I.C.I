import { describe, expect, it } from 'vitest'
import type { IndicatorPlot } from './chart-indicators'
import { NO_VALUE, formatLegendValue, indicatorSentence, legendRows } from './indicator-legend'

function plot(over: Partial<IndicatorPlot> = {}): IndicatorPlot {
  return {
    key: 'a:value',
    instanceId: 'a',
    kind: 'line',
    paneIndex: 0,
    data: [
      { time: 60, value: 1.5 },
      { time: 120, value: 2.25 },
      { time: 180, value: 3 },
    ],
    colorSlot: 0,
    color: null,
    lineWidth: null,
    title: 'EMA (20)',
    label: 'EMA (20)',
    outputKey: 'value',
    fixedRange: null,
    referenceLevels: [],
    onPriceScale: true,
    ...over,
  }
}

describe('formatLegendValue (M6.260)', () => {
  it('uses two decimals from 1 upward and four below 1, with grouping', () => {
    expect(formatLegendValue(58.2345)).toBe('58.23')
    expect(formatLegendValue(82_595.25)).toBe('82,595.25')
    expect(formatLegendValue(0.123456)).toBe('0.1235')
    expect(formatLegendValue(-0.5)).toBe('-0.5000')
    expect(formatLegendValue(0)).toBe('0.00')
    expect(formatLegendValue(1.06767, 5)).toBe('1.06767') // on the price scale of a currency pair
  })
})

describe('legendRows (M6.179, M6.182)', () => {
  it('shows the latest defined value when there is no crosshair', () => {
    const [row] = legendRows([plot()], null)
    expect(row?.values[0]).toMatchObject({ outputKey: 'value', value: 3, text: '3.00' })
  })

  it('skips trailing whitespace points when looking for the latest value', () => {
    const data = [{ time: 60, value: 1 }, { time: 120, value: 2 }, { time: 180 }]
    const [row] = legendRows([plot({ data })], null)
    expect(row?.values[0]?.value).toBe(2)
  })

  it('shows the value at the bar under the crosshair', () => {
    expect(legendRows([plot()], 120)[0]?.values[0]?.text).toBe('2.25')
    expect(legendRows([plot()], 60)[0]?.values[0]?.text).toBe('1.50')
  })

  it('shows no number, never a zero, where the indicator has no value', () => {
    // before the first value (warm-up), after the last, between points, and on a whitespace point
    const data = [{ time: 120, value: 2 }, { time: 180 }, { time: 240, value: 4 }]
    for (const time of [60, 150, 180, 999]) {
      const value = legendRows([plot({ data })], time)[0]?.values[0]
      expect(value).toMatchObject({ outputKey: 'value', value: null, text: NO_VALUE })
    }
  })

  it('an indicator with nothing drawn at all shows no number', () => {
    expect(legendRows([plot({ data: [] })], null)[0]?.values[0]?.text).toBe(NO_VALUE)
  })

  it('agrees with a brute-force lookup on a long series', () => {
    const data = Array.from({ length: 500 }, (_, i) =>
      i % 7 === 3 ? { time: i * 60 } : { time: i * 60, value: i + 0.5 },
    )
    for (let i = 0; i < 500; i += 1) {
      const expected = data[i]?.value ?? null
      expect(legendRows([plot({ data })], i * 60)[0]?.values[0]?.value ?? null).toBe(expected)
    }
  })

  it('groups the outputs of one instance into one row, in plot order', () => {
    const macd = plot({ instanceId: 'm', label: 'MACD (12, 26, 9)', outputKey: 'macd' })
    const signal = plot({ instanceId: 'm', label: 'MACD (12, 26, 9)', outputKey: 'signal' })
    const histogram = plot({
      instanceId: 'm',
      label: 'MACD (12, 26, 9)',
      outputKey: 'histogram',
      kind: 'histogram',
    })
    const ema = plot({ instanceId: 'e' })
    const rows = legendRows([macd, signal, histogram, ema], null)
    expect(rows.map((r) => r.instanceId)).toEqual(['m', 'e'])
    expect(rows[0]?.values.map((v) => v.outputKey)).toEqual(['macd', 'signal', 'histogram'])
    expect(rows[0]?.label).toBe('MACD (12, 26, 9)')
  })

  it('keeps each instance colour so two EMAs stay distinguishable', () => {
    const rows = legendRows(
      [
        plot({ instanceId: 'a', colorSlot: 0 }),
        plot({ instanceId: 'b', colorSlot: 1, color: '#f00' }),
      ],
      null,
    )
    expect(rows.map((r) => [r.values[0]?.colorSlot, r.values[0]?.color])).toEqual([
      [0, null],
      [1, '#f00'],
    ])
  })

  it('gives each output of one instance its own colour slot, and none to a histogram', () => {
    const lines = [
      plot({ instanceId: 'm', label: 'MACD', outputKey: 'macd', colorSlot: 2 }),
      plot({ instanceId: 'm', label: 'MACD', outputKey: 'signal', colorSlot: 3 }),
      plot({
        instanceId: 'm',
        label: 'MACD',
        outputKey: 'histogram',
        colorSlot: 4,
        kind: 'histogram',
      }),
    ]
    const [row] = legendRows(lines, null)
    expect(row?.values.map((v) => [v.outputKey, v.colorSlot, v.signColoured])).toEqual([
      ['macd', 2, false],
      ['signal', 3, false],
      ['histogram', 4, true],
    ])
  })

  it('has no rows when nothing is drawn', () => {
    expect(legendRows([], null)).toEqual([])
  })
})

describe('indicatorSentence (M6.274)', () => {
  it('is empty when no indicator is drawn', () => {
    expect(indicatorSentence([], null)).toBe('')
  })

  it('reads the latest values when no bar is asked for, and the values of a bar when it is', () => {
    expect(indicatorSentence([plot()], null)).toBe('Indicators: EMA (20) 3.00.')
    expect(indicatorSentence([plot()], 120)).toBe('Indicators: EMA (20) 2.25.')
  })

  it('says "no value" in words for a bar before the first value, never a zero', () => {
    expect(indicatorSentence([plot()], 30)).toBe('Indicators: EMA (20) no value.')
  })

  it('names the outputs only when an indicator has several, and separates indicators', () => {
    const macd = (outputKey: string, value: number): IndicatorPlot =>
      plot({
        key: `m:${outputKey}`,
        instanceId: 'm',
        label: 'MACD (12, 26, 9)',
        title: `MACD (12, 26, 9) ${outputKey}`,
        outputKey,
        data: [{ time: 120, value }],
      })
    expect(indicatorSentence([plot(), macd('macd', 0.5), macd('signal', 0.25)], 120)).toBe(
      'Indicators: EMA (20) 2.25; MACD (12, 26, 9) macd 0.5000, signal 0.2500.',
    )
  })
})
