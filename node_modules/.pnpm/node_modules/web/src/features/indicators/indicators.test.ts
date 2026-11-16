import { describe, expect, it } from 'vitest'
import type { components } from '../../api/schema'
import {
  allocatePanes,
  afterRemove,
  isVersionConflict,
  MAX_VISIBLE_SEPARATE_PANES,
  moveInstance,
  needsLiveCalculation,
  type IndicatorInstance,
} from './indicator-instances'
import {
  fixedRangeFor,
  histogramPoints,
  linePoints,
  nsToChartSeconds,
  plotDescriptors,
  qualityWarning,
  referenceLines,
  seriesLabel,
  usesPriceScale,
  warmupMessage,
} from './indicator-plots'
import {
  groupForPicker,
  indicatorAvailability,
  pickerGroup,
  searchIndicators,
  type IndicatorDefinition,
} from './indicator-registry'
import {
  CalculationGuard,
  defaultDraft,
  isDirty,
  toParameters,
  validateDraft,
} from './indicator-settings'

type Series = components['schemas']['IndicatorSeriesOut']

function definition(
  overrides: Partial<IndicatorDefinition> & { indicator_id: string },
): IndicatorDefinition {
  return {
    label: overrides.indicator_id.toUpperCase(),
    aliases: [],
    category: 'OVERLAY',
    dependence: 'FINITE_WINDOW',
    algorithm_version: '1',
    parameters: [],
    outputs: ['value'],
    default_source: null,
    needs_volume: false,
    needs_session_anchors: false,
    profiles: ['PLATFORM_V1'],
    minimum_lookback: 1,
    recommended_preroll: 0,
    rendering: {
      pane_policy: 'SEPARATE',
      plots: [],
      reference_lines: [],
      optional_reference_lines: [],
    },
    ...overrides,
  }
}

const RSI = definition({
  indicator_id: 'rsi',
  label: 'Relative Strength Index',
  category: 'OSCILLATOR',
  parameters: [
    { name: 'length', kind: 'int', default: 14, minimum: 1, maximum: 5000, choices: [] },
  ],
  default_source: 'CLOSE',
  rendering: {
    pane_policy: 'SEPARATE',
    plots: [{ output_key: 'value', plot_type: 'LINE', scale_policy: 'BOUNDED_0_100' }],
    reference_lines: [30, 70],
    optional_reference_lines: [50],
  },
})
const MACD = definition({
  indicator_id: 'macd',
  label: 'MACD',
  category: 'MOMENTUM_MULTI_SERIES',
  parameters: [
    { name: 'fast', kind: 'int', default: 12, minimum: 1, maximum: 5000, choices: [] },
    { name: 'slow', kind: 'int', default: 26, minimum: 2, maximum: 5000, choices: [] },
    { name: 'signal', kind: 'int', default: 9, minimum: 1, maximum: 5000, choices: [] },
  ],
  outputs: ['macd', 'signal', 'histogram'],
  default_source: 'CLOSE',
  rendering: {
    pane_policy: 'SEPARATE',
    plots: [
      { output_key: 'histogram', plot_type: 'HISTOGRAM', scale_policy: 'AUTOSCALE_INCLUDE_ZERO' },
      { output_key: 'macd', plot_type: 'LINE', scale_policy: 'AUTOSCALE_INCLUDE_ZERO' },
    ],
    reference_lines: [0],
    optional_reference_lines: [],
  },
})
const RMA = definition({
  indicator_id: 'rma',
  label: 'Smoothed Moving Average (RMA)',
  aliases: ['SMMA', 'Wilder MA', 'Wilder smoothing'],
  default_source: 'CLOSE',
})
const BB = definition({
  indicator_id: 'bb',
  label: 'Bollinger Bands',
  aliases: ['Bollinger'],
  category: 'OVERLAY',
})
const DMI = definition({
  indicator_id: 'dmi',
  label: 'Directional Movement (DMI/ADX)',
  aliases: ['ADX', 'DMI'],
  category: 'TREND_STRENGTH',
})
const VWAP = definition({
  indicator_id: 'vwap',
  label: 'Volume Weighted Average Price',
  needs_volume: true,
  needs_session_anchors: true,
})
const ALL = [RSI, MACD, RMA, BB, DMI, VWAP]

describe('searchIndicators (M6.168)', () => {
  it('finds by name, short name, alias and category, case-insensitively', () => {
    expect(searchIndicators(ALL, 'smma')[0]?.indicator_id).toBe('rma')
    expect(searchIndicators(ALL, 'BB')[0]?.indicator_id).toBe('bb')
    expect(searchIndicators(ALL, 'directional')[0]?.indicator_id).toBe('dmi')
    expect(searchIndicators(ALL, 'wilder')[0]?.indicator_id).toBe('rma')
    expect(searchIndicators(ALL, 'volatility').map((d) => d.indicator_id)).toContain('bb')
  })

  it('ranks an exact id or alias above a substring, and returns everything for an empty query', () => {
    expect(searchIndicators(ALL, 'rsi')[0]?.indicator_id).toBe('rsi')
    expect(searchIndicators(ALL, '   ')).toHaveLength(ALL.length)
    expect(searchIndicators(ALL, 'zzz')).toEqual([])
  })

  it('groups the picker into Trend / Momentum / Volatility / Volume', () => {
    expect(pickerGroup(RSI)).toBe('Momentum')
    expect(pickerGroup(BB)).toBe('Volatility')
    expect(pickerGroup(VWAP)).toBe('Volume')
    expect(pickerGroup(definition({ indicator_id: 'new', category: 'VOLUME_CUMULATIVE' }))).toBe(
      'Volume',
    )
    const groups = groupForPicker(ALL)
    expect(groups.map((g) => g.group)).toEqual(['Trend', 'Momentum', 'Volatility', 'Volume'])
  })

  it('disables what the series cannot support and says why instead of hiding it (M6.230)', () => {
    expect(indicatorAvailability(RSI, { hasVolume: false, hasSessionAnchors: false }).enabled).toBe(
      true,
    )
    const noVolume = indicatorAvailability(VWAP, { hasVolume: false, hasSessionAnchors: true })
    expect(noVolume).toMatchObject({ enabled: false })
    expect(noVolume.reason).toMatch(/no volume/)
    expect(
      indicatorAvailability(VWAP, { hasVolume: true, hasSessionAnchors: false }).reason,
    ).toMatch(/Session boundaries/)
  })
})

describe('settings drafts (M6.173-M6.176)', () => {
  it('starts from the registry defaults, never from values duplicated in the UI', () => {
    expect(defaultDraft(RSI)).toEqual({ length: 14, source: 'CLOSE' })
    expect(defaultDraft(MACD)).toEqual({ fast: 12, slow: 26, signal: 9, source: 'CLOSE' })
  })

  it('validates locally with inline messages and never swaps values', () => {
    expect(validateDraft(RSI, { length: '0', source: 'CLOSE' }).length).toMatch(/at least 1/)
    expect(validateDraft(RSI, { length: '14.5' }).length).toMatch(/whole number/)
    expect(validateDraft(RSI, { length: 'abc' }).length).toMatch(/must be a number/)
    expect(validateDraft(RSI, { length: 99999 }).length).toMatch(/at most 5000/)
    expect(validateDraft(MACD, { fast: 30, slow: 10, signal: 9 }).fast).toBe(
      'Fast length must be smaller than slow length.',
    )
    expect(validateDraft(MACD, { fast: 12, slow: 26, signal: 9 })).toEqual({})
    expect(validateDraft(RMA, { source: 'CLOSE' }).source).toBeUndefined()
    expect(validateDraft(DMI, { source: 'CLOSE' }).source).toMatch(/does not take a price source/)
  })

  it('sends numbers as numbers and reports whether Apply would change anything', () => {
    expect(toParameters(RSI, { length: '21', source: 'HL2' })).toEqual({
      length: 21,
      source: 'HL2',
    })
    const applied = { length: 14, source: 'CLOSE' }
    expect(isDirty(RSI, applied, { length: '14', source: 'CLOSE' })).toBe(false) // "14" is 14
    expect(isDirty(RSI, applied, { length: 15, source: 'CLOSE' })).toBe(true)
    expect(isDirty(RSI, applied, { length: 14, source: 'HL2' })).toBe(true)
  })

  it('a late RSI 14 response can never overwrite RSI 7 (M6.176)', () => {
    const guard = new CalculationGuard()
    const first = guard.begin('a')
    const second = guard.begin('a')
    const third = guard.begin('a') // 14 -> 9 -> 7
    expect([guard.isCurrent('a', first), guard.isCurrent('a', second)]).toEqual([false, false])
    expect(guard.isCurrent('a', third)).toBe(true)
    expect(guard.begin('b')).toBe(1) // instances are independent
    guard.forget('a')
    expect(guard.isCurrent('a', third)).toBe(false) // a removed instance drops late responses
  })
})

const NS = 1_000_000_000n
function series(values: (number | null)[], overrides: Partial<Series> = {}): Series {
  return {
    instance_id: 'i',
    indicator_id: 'rsi',
    algorithm_version: 'rsi/1',
    spec_hash: 'h',
    compatibility_profile: 'PLATFORM_V1',
    outputs: ['value'],
    points: values.map((value, index) => ({
      time_ns: String(BigInt(1_700_000_040 + index * 60) * NS + 123n),
      values: { value },
      state: value === null ? 'WARMUP' : 'VALID',
      gap_taint: false,
      contains_provisional_bar: false,
      contains_revised_bar: false,
      input_revision: 1,
    })),
    warmup: { first_valid_time_ns: '1', bars_required: 15, bars_available: values.length },
    quality: { gap_quality: 'CLEAN', contains_provisional_bar: false, contains_revised_bar: false },
    error: null,
    ...overrides,
  }
}

describe('plot data (M6.182-M6.186)', () => {
  it('uses canonical UTC seconds, like the candles', () => {
    expect(nsToChartSeconds('1700000040123456789')).toBe(1_700_000_040)
  })

  it('draws nothing during warm-up (never a zero) and starts at the first valid time', () => {
    const data = linePoints(series([null, null, 55, 56]), 'value')
    expect(data).toEqual([
      { time: 1_700_000_160, value: 55 },
      { time: 1_700_000_220, value: 56 },
    ])
  })

  it('breaks the line at an undefined value with an explicit whitespace point', () => {
    const data = linePoints(series([50, 51, null, 53]), 'value')
    expect(data[2]).toEqual({ time: 1_700_000_160 }) // whitespace: no value key, not 0
    expect('value' in (data[2] ?? {})).toBe(false)
    expect(data.filter((d) => d.value === 0)).toEqual([])
  })

  it('colours a histogram by sign with semantic tokens', () => {
    const data = histogramPoints(series([1.5, -0.5, 0]), 'value')
    expect(data.map((d) => d.colorToken)).toEqual(['positive', 'negative', 'positive'])
  })

  it('builds plots from the backend rendering metadata, not from the indicator name', () => {
    const plots = plotDescriptors(series([1, 2]), MACD.rendering)
    expect(plots.map((p) => [p.outputKey, p.plotType])).toEqual([
      ['histogram', 'HISTOGRAM'],
      ['macd', 'LINE'],
    ])
    expect(usesPriceScale(BB.rendering)).toBe(false) // this fixture has the default SEPARATE policy
    expect(usesPriceScale({ ...BB.rendering, pane_policy: 'PRICE_OVERLAY' })).toBe(true)
  })

  it('fixes the visible range only for bounded oscillators', () => {
    expect(fixedRangeFor('BOUNDED_0_100')).toEqual({ min: 0, max: 100 })
    for (const policy of [
      'PRICE',
      'AUTOSCALE',
      'AUTOSCALE_INCLUDE_ZERO',
      'AUTOSCALE_NONNEGATIVE',
    ]) {
      expect(fixedRangeFor(policy)).toBeNull()
    }
  })

  it('reference lines are style state: user levels win, the registry defaults otherwise', () => {
    expect(referenceLines(RSI.rendering, null)).toEqual([30, 70])
    expect(referenceLines(RSI.rendering, [75, 25, 75, Number.NaN])).toEqual([25, 75])
    expect(referenceLines(RSI.rendering, [])).toEqual([])
  })

  it('states quality and warm-up plainly', () => {
    expect(qualityWarning(series([1]))).toBeNull()
    expect(
      qualityWarning(
        series([1], {
          quality: {
            gap_quality: 'TAINTED_INPUT_GAP',
            contains_provisional_bar: false,
            contains_revised_bar: false,
          },
        }),
      ),
    ).toMatch(/data gap/)
    expect(
      qualityWarning(
        series([1], {
          quality: {
            gap_quality: 'CLEAN',
            contains_provisional_bar: true,
            contains_revised_bar: false,
          },
        }),
      ),
    ).toMatch(/still forming/)
    expect(qualityWarning(series([], { error: 'this indicator requires volume' }))).toBe(
      'this indicator requires volume',
    )
    const short = series([null, null], {
      warmup: { first_valid_time_ns: null, bars_required: 15, bars_available: 8 },
    })
    expect(warmupMessage(short)).toBe('Needs 15 bars; 8 available.')
    expect(warmupMessage(series([5]))).toBeNull()
  })

  it('labels an instance with its parameters', () => {
    expect(seriesLabel(RSI, { length: 14 })).toBe('RSI (14)')
    expect(seriesLabel(MACD, { fast: 12, slow: 26, signal: 9 })).toBe('MACD (12, 26, 9)')
    expect(seriesLabel(VWAP, {})).toBe('VWAP')
  })
})

function instance(id: string, indicator: string, order: number, visible = true): IndicatorInstance {
  return {
    instance_id: id,
    indicator_id: indicator,
    parameters: {},
    style: {},
    pane_order: order,
    visible,
    collapsed: false,
  }
}
const policyOf = (id: string): 'PRICE_OVERLAY' | 'SEPARATE' =>
  ['sma', 'ema', 'bb', 'vwap'].includes(id) ? 'PRICE_OVERLAY' : 'SEPARATE'

describe('instances and panes (M6.157, M6.170, M6.177-M6.178, M6.189-M6.190)', () => {
  it('allocates panes dynamically from 2, overlays share the price pane', () => {
    const instances = [
      instance('a', 'ema', 0),
      instance('b', 'rsi', 1),
      instance('c', 'ema', 2), // EMA 20 / EMA 50 coexist: keyed by id, not name
      instance('d', 'macd', 3),
    ]
    const map = allocatePanes(instances, policyOf)
    expect(map.get('a')).toEqual({ kind: 'PRICE' })
    expect(map.get('c')).toEqual({ kind: 'PRICE' })
    expect(map.get('b')).toEqual({ kind: 'PANE', paneIndex: 2 })
    expect(map.get('d')).toEqual({ kind: 'PANE', paneIndex: 3 })
  })

  it('hiding an instance releases its pane so the next one moves up; nothing is removed', () => {
    const instances = [instance('b', 'rsi', 0, false), instance('d', 'macd', 1)]
    const map = allocatePanes(instances, policyOf)
    expect(map.get('b')).toEqual({ kind: 'HIDDEN' })
    expect(map.get('d')).toEqual({ kind: 'PANE', paneIndex: 2 })
    expect(needsLiveCalculation(instances[0]!)).toBe(false)
    expect(needsLiveCalculation(instances[1]!)).toBe(true)
  })

  it('without a volume pane the indicator panes start one earlier', () => {
    const map = allocatePanes([instance('b', 'rsi', 0)], policyOf, false)
    expect(map.get('b')).toEqual({ kind: 'PANE', paneIndex: 1 })
  })

  it('stops drawing separate panes beyond the guard and says so', () => {
    const many = Array.from({ length: MAX_VISIBLE_SEPARATE_PANES + 2 }, (_, i) =>
      instance(`i${i}`, 'rsi', i),
    )
    const map = allocatePanes(many, policyOf)
    const over = [...map.values()].filter((a) => a.kind === 'OVER_LIMIT')
    expect(over).toHaveLength(2)
  })

  it('moves an instance and returns the full ordered id list the backend needs', () => {
    const instances = [instance('a', 'ema', 0), instance('b', 'rsi', 1), instance('c', 'macd', 2)]
    expect(moveInstance(instances, 'c', 0)).toEqual(['c', 'a', 'b'])
    expect(moveInstance(instances, 'a', 99)).toEqual(['b', 'c', 'a'])
    expect(moveInstance(instances, 'b', -5)).toEqual(['b', 'a', 'c'])
    expect(() => moveInstance(instances, 'zzz', 0)).toThrow(RangeError)
  })

  it('removing leaves no orphan and recognises a layout version conflict', () => {
    const instances = [instance('a', 'ema', 0), instance('b', 'rsi', 1)]
    expect(afterRemove(instances, 'a').map((i) => i.instance_id)).toEqual(['b'])
    expect(isVersionConflict({ shape: { code: 'CHART_LAYOUT_VERSION_CONFLICT' } })).toBe(true)
    expect(isVersionConflict({ shape: { code: 'VALIDATION_ERROR' } })).toBe(false)
    expect(isVersionConflict(new Error('x'))).toBe(false)
    expect(isVersionConflict(null)).toBe(false)
  })
})
