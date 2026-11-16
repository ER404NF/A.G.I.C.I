// M6.154-M6.164: from calculated indicator series to what the controller draws. Pure. The pane and
// scale of every plot come from the backend rendering metadata, never from an indicator's name, and
// each instance keeps its own colour so EMA 20 and EMA 50 stay distinguishable.
import type { components } from '../../../api/schema'
import {
  allocatePanes,
  moveInstance,
  type IndicatorInstance,
  type PaneAssignment,
} from '../../indicators/indicator-instances'
import {
  fixedRangeFor,
  plotDescriptors,
  qualityWarning,
  referenceLines,
  seriesLabel,
  warmupMessage,
  type HistogramDatum,
  type LineDatum,
} from '../../indicators/indicator-plots'
import type { IndicatorDefinition } from '../../indicators/indicator-registry'
import { defaultDraft, toParameters } from '../../indicators/indicator-settings'

type Series = components['schemas']['IndicatorSeriesOut']

// A locally chosen indicator (not yet persisted as a layout): identity is the UUID, never the name.
export interface ChosenIndicator {
  instanceId: string
  indicatorId: string
  parameters: Record<string, string | number | boolean | null>
  visible: boolean
  style: Record<string, unknown> // M6.172: presentation only, validated by the server's allow-list
}

export interface IndicatorPlot {
  key: string // instance id + output, stable across recalculations
  instanceId: string
  kind: 'line' | 'histogram'
  paneIndex: number // 0 = the price pane
  data: LineDatum[] | HistogramDatum[]
  // Index into the palette, used when `color` is null (histograms colour by sign). An instance
  // starts at its own slot and each further OUTPUT takes the next one, so the lines of one
  // indicator (BB bands, Stochastic K/D, DMI) are told apart by colour, not only by label (M6.251).
  colorSlot: number
  color: string | null // M6.172 `style.color`: overrides the palette for a LINE plot
  lineWidth: number | null // M6.172 `style.line_width`: overrides the default line width
  title: string
  label: string // the instance's own label, e.g. "MACD (12, 26, 9)" (the legend groups by it)
  outputKey: string // which output of the instance this plot draws, e.g. "signal"
  fixedRange: { min: number; max: number } | null
  referenceLevels: number[]
  onPriceScale: boolean
}

export interface IndicatorNote {
  instanceId: string
  label: string
  message: string
}

export interface IndicatorLayer {
  plots: IndicatorPlot[]
  notes: IndicatorNote[] // warm-up, quality, error and over-limit messages the UI shows
}

const NO_VOLUME_PANE = false

export function buildIndicatorLayer(
  chosen: readonly ChosenIndicator[],
  series: readonly Series[],
  registry: readonly IndicatorDefinition[],
  notBeforeSeconds: number | null = null,
): IndicatorLayer {
  const definitions = new Map(registry.map((d) => [d.indicator_id, d]))
  const byInstance = new Map(series.map((s) => [s.instance_id, s]))
  const instances: IndicatorInstance[] = chosen.map((c, order) => ({
    instance_id: c.instanceId,
    indicator_id: c.indicatorId,
    parameters: c.parameters,
    style: c.style,
    pane_order: order,
    visible: c.visible,
    collapsed: false,
  }))
  const assignments = allocatePanes(
    instances,
    (id) =>
      definitions.get(id)?.rendering.pane_policy === 'PRICE_OVERLAY' ? 'PRICE_OVERLAY' : 'SEPARATE',
    NO_VOLUME_PANE,
  )

  const plots: IndicatorPlot[] = []
  const notes: IndicatorNote[] = []
  chosen.forEach((item, slot) => {
    const definition = definitions.get(item.indicatorId)
    const assignment: PaneAssignment = assignments.get(item.instanceId) ?? { kind: 'HIDDEN' }
    if (definition === undefined || assignment.kind === 'HIDDEN') return
    const label = seriesLabel(definition, item.parameters)
    if (assignment.kind === 'OVER_LIMIT') {
      notes.push({
        instanceId: item.instanceId,
        label,
        message: 'Not drawn: too many indicator panes.',
      })
      return
    }
    const result = byInstance.get(item.instanceId)
    if (result === undefined) return
    const warning = qualityWarning(result) ?? warmupMessage(result)
    if (warning !== null) notes.push({ instanceId: item.instanceId, label, message: warning })
    if (result.error) return // an errored indicator draws nothing; the note says why
    const paneIndex = assignment.kind === 'PRICE' ? 0 : assignment.paneIndex
    // M6.172: `color`/`line_width` are the only style keys wired to the chart so far (histogram
    // colouring, reference-line style and pane height ratio are not built yet); the default is the
    // palette-by-slot colour and the controller's own default width, exactly as before this existed.
    const styleColor = typeof item.style.color === 'string' ? item.style.color : null
    const styleLineWidth = typeof item.style.line_width === 'number' ? item.style.line_width : null
    for (const [outputIndex, descriptor] of plotDescriptors(
      result,
      definition.rendering,
    ).entries()) {
      // the calculation prerolls before the first candle; nothing is drawn where there is none
      const data = (
        notBeforeSeconds === null
          ? descriptor.data
          : descriptor.data.filter((datum) => datum.time >= notBeforeSeconds)
      ) as IndicatorPlot['data']
      if (data.length === 0) continue
      plots.push({
        key: `${item.instanceId}:${descriptor.outputKey}`,
        instanceId: item.instanceId,
        kind: descriptor.plotType === 'HISTOGRAM' ? 'histogram' : 'line',
        paneIndex,
        data,
        colorSlot: slot + outputIndex,
        color: styleColor,
        lineWidth: styleLineWidth,
        title: definition.rendering.plots.length > 1 ? `${label} ${descriptor.outputKey}` : label,
        label,
        outputKey: descriptor.outputKey,
        fixedRange: fixedRangeFor(descriptor.scalePolicy),
        referenceLevels:
          assignment.kind === 'PRICE' ? [] : referenceLines(definition.rendering, null),
        onPriceScale: assignment.kind === 'PRICE',
      })
    }
  })
  return { plots, notes }
}

// The time range an indicator calculation needs: everything the chart holds, PLUS a preroll of
// bars before it so an indicator with a long lookback is valid from the first visible bar (M6.4).
export function calculationRange(
  loaded: { startNs: bigint; endNs: bigint },
  timeframeSeconds: number,
  prerollBars: number,
): { startNs: string; endNs: string } {
  const preroll = BigInt(Math.max(0, prerollBars)) * BigInt(timeframeSeconds) * 1_000_000_000n
  const start = loaded.startNs - preroll
  return { startNs: (start < 0n ? 0n : start).toString(), endNs: loaded.endNs.toString() }
}

export const INDICATOR_PALETTE_SIZE = 5

export const MAX_CHOSEN = 8

// Move one chosen indicator to a new position among its siblings; returns the full ordered
// instance id list the backend `/reorder` needs (M6.190). `chosen` arrives already in pane_order
// order (the server returns instances that way), so an item's array index IS its pane_order —
// the same assumption `buildIndicatorLayer` above makes.
export function reorderedIds(
  chosen: readonly ChosenIndicator[],
  instanceId: string,
  toIndex: number,
): string[] {
  const instances: IndicatorInstance[] = chosen.map((c, order) => ({
    instance_id: c.instanceId,
    indicator_id: c.indicatorId,
    parameters: c.parameters,
    style: c.style,
    pane_order: order,
    visible: c.visible,
    collapsed: false,
  }))
  return moveInstance(instances, instanceId, toIndex)
}

// A new instance with the registry's default parameters and a fresh identity.
export function newChosen(definition: IndicatorDefinition): ChosenIndicator {
  return {
    instanceId: crypto.randomUUID(),
    indicatorId: definition.indicator_id,
    parameters: toParameters(definition, defaultDraft(definition)),
    visible: true,
    style: {},
  }
}

// One line per distinct message, naming every indicator it applies to, so three indicators sharing
// the same "bar still forming" caveat show one note instead of three.
export function summarizeNotes(notes: readonly IndicatorNote[]): IndicatorNote[] {
  const byMessage = new Map<string, IndicatorNote & { labels: string[] }>()
  for (const note of notes) {
    const known = byMessage.get(note.message)
    if (known === undefined) byMessage.set(note.message, { ...note, labels: [note.label] })
    else if (!known.labels.includes(note.label)) known.labels.push(note.label)
  }
  return [...byMessage.values()].map(({ labels, message, instanceId }) => ({
    instanceId,
    label: labels.join(', '),
    message: labels.length > 0 && labels[0] !== '' ? `${labels.join(', ')}: ${message}` : message,
  }))
}

const NS_PER_DAY = 86_400n * 1_000_000_000n

// The end of a calculation request, rounded up to the next UTC midnight. The request is part of the
// calculation's cache key; live bars grow the chart's loaded range every minute, and a key that
// moved with them would fetch the whole calculation again for every bar the live socket already
// delivers. Bars past the loaded range simply do not exist yet, so asking for them changes nothing
// but how long one answer stays valid (until the day turns, or the chart loads another span).
export function stableCalculationEnd(endNs: string): string {
  const end = BigInt(endNs)
  return (((end + NS_PER_DAY - 1n) / NS_PER_DAY) * NS_PER_DAY).toString()
}
