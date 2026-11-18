import { describe, expect, it } from 'vitest'
import type { IndicatorDefinition } from '../../indicators/indicator-registry'
import {
  buildIndicatorLayer,
  calculationRange,
  MAX_CHOSEN,
  newChosen,
  reorderedIds,
  summarizeNotes,
  type ChosenIndicator,
} from './chart-indicators'

function definition(
  id: string,
  policy: 'PRICE_OVERLAY' | 'SEPARATE',
  plots: { output_key: string; plot_type: string; scale_policy: string }[],
  reference: number[] = [],
): IndicatorDefinition {
  return {
    indicator_id: id,
    label: id.toUpperCase(),
    aliases: [],
    category: 'TREND',
    dependence: 'PRICE',
    algorithm_version: '1',
    parameters: [
      { name: 'length', kind: 'INT', default: 20, minimum: 1, maximum: 500, choices: [] },
    ],
    outputs: plots.map((p) => p.output_key),
    default_source: null,
    needs_volume: false,
    needs_session_anchors: false,
    profiles: [],
    minimum_lookback: 20,
    recommended_preroll: 100,
    rendering: {
      pane_policy: policy,
      plots,
      reference_lines: reference,
      optional_reference_lines: [],
    },
  } as IndicatorDefinition
}

const EMA = definition('ema', 'PRICE_OVERLAY', [
  { output_key: 'value', plot_type: 'LINE', scale_policy: 'PRICE' },
])
const RSI = definition(
  'rsi',
  'SEPARATE',
  [{ output_key: 'value', plot_type: 'LINE', scale_policy: 'BOUNDED_0_100' }],
  [30, 70],
)
const MACD = definition('macd', 'SEPARATE', [
  { output_key: 'histogram', plot_type: 'HISTOGRAM', scale_policy: 'AUTOSCALE_INCLUDE_ZERO' },
  { output_key: 'macd', plot_type: 'LINE', scale_policy: 'AUTOSCALE_INCLUDE_ZERO' },
])
const REGISTRY = [EMA, RSI, MACD]

function chosen(
  id: string,
  indicatorId: string,
  over: Partial<ChosenIndicator> = {},
): ChosenIndicator {
  return {
    instanceId: id,
    indicatorId,
    parameters: { length: 20 },
    visible: true,
    style: {},
    ...over,
  }
}

function series(
  instanceId: string,
  indicatorId: string,
  outputs: Record<string, (number | null)[]>,
  over: Record<string, unknown> = {},
) {
  const keys = Object.keys(outputs)
  const length = outputs[keys[0]!]!.length
  return {
    instance_id: instanceId,
    indicator_id: indicatorId,
    algorithm_version: '1',
    spec_hash: 'x',
    compatibility_profile: 'PLATFORM_V1',
    outputs: keys,
    points: Array.from({ length }, (_, i) => ({
      time_ns: `${(1_700_000_000 + i * 86_400) * 1_000_000_000}`,
      values: Object.fromEntries(keys.map((k) => [k, outputs[k]![i] ?? null])),
    })),
    warmup: { first_valid_time_ns: '1', bars_required: 20, bars_available: length },
    quality: { gap_quality: 'CLEAN', contains_provisional_bar: false, contains_revised_bar: false },
    error: null,
    ...over,
  } as never
}

describe('buildIndicatorLayer (M6.154-M6.164)', () => {
  it('puts an overlay on the price pane and an oscillator in its own pane, from metadata', () => {
    const layer = buildIndicatorLayer(
      [chosen('a', 'ema'), chosen('b', 'rsi')],
      [series('a', 'ema', { value: [1, 2] }), series('b', 'rsi', { value: [40, 60] })],
      REGISTRY,
    )
    const [ema, rsi] = layer.plots
    expect(ema).toMatchObject({
      paneIndex: 0,
      onPriceScale: true,
      fixedRange: null,
      referenceLevels: [],
    })
    expect(rsi).toMatchObject({
      paneIndex: 1,
      onPriceScale: false,
      fixedRange: { min: 0, max: 100 },
      referenceLevels: [30, 70],
    })
  })

  it('separate panes follow the chosen order and a hidden one releases its pane', () => {
    const list = [chosen('r', 'rsi'), chosen('m', 'macd', { visible: false }), chosen('r2', 'rsi')]
    const layer = buildIndicatorLayer(
      list,
      [
        series('r', 'rsi', { value: [1, 2] }),
        series('m', 'macd', { histogram: [1, 2], macd: [1, 2] }),
        series('r2', 'rsi', { value: [3, 4] }),
      ],
      REGISTRY,
    )
    expect(layer.plots.map((p) => [p.instanceId, p.paneIndex])).toEqual([
      ['r', 1],
      ['r2', 2],
    ])
  })

  it('two EMAs stay distinct: their own keys and colour slots', () => {
    const layer = buildIndicatorLayer(
      [chosen('a', 'ema'), chosen('b', 'ema', { parameters: { length: 50 } })],
      [series('a', 'ema', { value: [1, 2] }), series('b', 'ema', { value: [3, 4] })],
      REGISTRY,
    )
    expect(layer.plots.map((p) => p.key)).toEqual(['a:value', 'b:value'])
    expect(layer.plots.map((p) => p.colorSlot)).toEqual([0, 1])
    expect(layer.plots.map((p) => p.title)).toEqual(['EMA (20)', 'EMA (50)'])
  })

  it('a custom colour or line width in style overrides the palette default (M6.172)', () => {
    const layer = buildIndicatorLayer(
      [
        chosen('a', 'ema', { style: { color: '#ff0000', line_width: 3 } }),
        chosen('b', 'ema', { parameters: { length: 50 } }), // no style: falls back to the palette
      ],
      [series('a', 'ema', { value: [1, 2] }), series('b', 'ema', { value: [3, 4] })],
      REGISTRY,
    )
    expect(layer.plots.map((p) => [p.color, p.lineWidth])).toEqual([
      ['#ff0000', 3],
      [null, null],
    ])
  })

  it('ignores a wrongly-typed style value rather than crashing or applying it', () => {
    const layer = buildIndicatorLayer(
      [chosen('a', 'ema', { style: { color: 123, line_width: 'wide' } })],
      [series('a', 'ema', { value: [1, 2] })],
      REGISTRY,
    )
    expect(layer.plots[0]).toMatchObject({ color: null, lineWidth: null })
  })

  it('a multi-output indicator gets a histogram and a line, each titled by its output', () => {
    const layer = buildIndicatorLayer(
      [chosen('m', 'macd')],
      [series('m', 'macd', { histogram: [1, -1], macd: [2, 3] })],
      REGISTRY,
    )
    expect(layer.plots.map((p) => [p.kind, p.title])).toEqual([
      ['histogram', 'MACD (20) histogram'],
      ['line', 'MACD (20) macd'],
    ])
    expect(layer.plots[0]!.data).toMatchObject([
      { colorToken: 'positive' },
      { colorToken: 'negative' },
    ])
  })

  it('gives each output of one instance the next palette slot so its lines differ (M6.251)', () => {
    const layer = buildIndicatorLayer(
      [chosen('a', 'ema'), chosen('m', 'macd')],
      [
        series('a', 'ema', { value: [1, 2] }),
        series('m', 'macd', { histogram: [1, -1], macd: [2, 3] }),
      ],
      REGISTRY,
    )
    // the EMA is slot 0 with one output; MACD starts at its own slot 1, its next output takes slot 2
    expect(layer.plots.map((p) => [p.instanceId, p.outputKey, p.colorSlot])).toEqual([
      ['a', 'value', 0],
      ['m', 'histogram', 1],
      ['m', 'macd', 2],
    ])
  })

  it('warm-up draws nothing as zero: the line starts at its first value', () => {
    const layer = buildIndicatorLayer(
      [chosen('a', 'ema')],
      [series('a', 'ema', { value: [null, null, 5, 6] })],
      REGISTRY,
    )
    expect((layer.plots[0]!.data as { value?: number }[]).map((d) => d.value)).toEqual([5, 6])
  })

  it('trims points that come from the preroll, before the first candle', () => {
    const first = 1_700_000_000 + 2 * 86_400
    const layer = buildIndicatorLayer(
      [chosen('a', 'ema')],
      [series('a', 'ema', { value: [1, 2, 3, 4] })],
      REGISTRY,
      first,
    )
    expect((layer.plots[0]!.data as { time: number }[]).map((d) => d.time)).toEqual([
      first,
      first + 86_400,
    ])
  })

  it('reports warm-up, quality and errors as notes, and draws nothing for an error', () => {
    const short = series(
      'a',
      'ema',
      { value: [null, null] },
      {
        warmup: { first_valid_time_ns: null, bars_required: 20, bars_available: 2 },
      },
    )
    const errored = series('b', 'rsi', { value: [1, 2] }, { error: 'INDICATOR_PARAMETER_INVALID' })
    const tainted = series(
      'c',
      'ema',
      { value: [1, 2] },
      {
        quality: {
          gap_quality: 'TAINTED_INPUT_GAP',
          contains_provisional_bar: false,
          contains_revised_bar: false,
        },
      },
    )
    const layer = buildIndicatorLayer(
      [chosen('a', 'ema'), chosen('b', 'rsi'), chosen('c', 'ema')],
      [short, errored, tainted],
      REGISTRY,
    )
    expect(layer.notes.map((n) => n.message)).toEqual([
      'Needs 20 bars; 2 available.',
      'INDICATOR_PARAMETER_INVALID',
      'Some values were calculated across a data gap.',
    ])
    expect(layer.plots.map((p) => p.instanceId)).toEqual(['c']) // only the tainted one still draws
  })

  it('an indicator beyond the pane limit is not drawn, and says why', () => {
    const many = Array.from({ length: 10 }, (_, i) => chosen(`r${i}`, 'rsi'))
    const layer = buildIndicatorLayer(
      many,
      many.map((c) => series(c.instanceId, 'rsi', { value: [1, 2] })),
      REGISTRY,
    )
    expect(layer.plots).toHaveLength(8)
    expect(layer.notes.map((n) => n.message)).toEqual(
      Array(2).fill('Not drawn: too many indicator panes.'),
    )
  })

  it('ignores instances the registry or the answer does not know', () => {
    const layer = buildIndicatorLayer([chosen('a', 'nope'), chosen('b', 'ema')], [], REGISTRY)
    expect(layer).toEqual({ plots: [], notes: [] })
  })
})

describe('calculationRange and newChosen', () => {
  it('extends the range back by a preroll of whole bars and never below zero', () => {
    const range = calculationRange(
      { startNs: 1_000_000_000_000n, endNs: 9_000_000_000_000n },
      60,
      10,
    )
    expect(range).toEqual({ startNs: '400000000000', endNs: '9000000000000' })
    expect(calculationRange({ startNs: 5n, endNs: 9n }, 60, 1000).startNs).toBe('0')
    expect(calculationRange({ startNs: 100n, endNs: 200n }, 60, -5).startNs).toBe('100')
  })

  it('a new instance has a fresh identity and the registry defaults', () => {
    const a = newChosen(EMA)
    const b = newChosen(EMA)
    expect(a.instanceId).not.toBe(b.instanceId)
    expect(a).toMatchObject({ indicatorId: 'ema', parameters: { length: 20 }, visible: true })
    expect(MAX_CHOSEN).toBe(8)
  })
})

describe('reorderedIds (M6.190)', () => {
  const items = [chosen('a', 'ema'), chosen('b', 'rsi'), chosen('c', 'macd')]

  it('moves an item to a new position and returns the full ordered id list', () => {
    expect(reorderedIds(items, 'c', 0)).toEqual(['c', 'a', 'b'])
    expect(reorderedIds(items, 'a', 1)).toEqual(['b', 'a', 'c'])
  })

  it('clamps to the ends instead of dropping off the list', () => {
    expect(reorderedIds(items, 'a', -5)).toEqual(['a', 'b', 'c'])
    expect(reorderedIds(items, 'a', 99)).toEqual(['b', 'c', 'a'])
  })

  it('moving the first item up, or the last item down, is a no-op', () => {
    expect(reorderedIds(items, 'a', -1)).toEqual(['a', 'b', 'c'])
    expect(reorderedIds(items, 'c', 3)).toEqual(['a', 'b', 'c'])
  })
})

describe('summarizeNotes', () => {
  it('shares one message across the indicators it applies to', () => {
    const note = (id: string, label: string, message: string) => ({
      instanceId: id,
      label,
      message,
    })
    expect(
      summarizeNotes([
        note('a', 'EMA (9)', 'Includes a bar that is still forming.'),
        note('b', 'RSI (14)', 'Includes a bar that is still forming.'),
        note('c', 'MACD', 'Needs 35 bars; 20 available.'),
        note('a', 'EMA (9)', 'Includes a bar that is still forming.'),
      ]).map((n) => n.message),
    ).toEqual([
      'EMA (9), RSI (14): Includes a bar that is still forming.',
      'MACD: Needs 35 bars; 20 available.',
    ])
  })
})
