// M5: the price chart for ONE instrument. It owns the canvas lifecycle and nothing else: data rules
// live in `ChartSession`, drawing calls in `LwcChartController`. A timeframe button changes the
// identity the session loads; the session drops any answer that arrives for an older identity.
import { useEffect, useMemo, useRef, useState, type JSX } from 'react'
import { useChartEvents } from '../../../services/events.service'
import { nsToIso, setAiChartContext } from '../../ai/chart-context'
import { fetchMarketBars, type MarketBarsResult } from '../../../services/market-data.service'
import { useIndicatorCalculation, useIndicatorRegistry } from '../../../services/indicators.service'
import { useIndicatorLayout } from '../../../services/indicator-layouts.service'
import type { ChartTimeframe } from '../chart-engine/chart.types'
import { createFetchBars } from '../chart-engine/chart-bars-fetcher'
import { ChartSession, type SessionSnapshot } from '../chart-engine/chart-session'
import { CHART_TIMEFRAMES } from '../chart-engine/chart-timeframes'
import { resolveChartColors } from '../chart-engine/chart-colors'
import { LwcChartController } from '../chart-engine/lwc-controller'
import {
  buildIndicatorLayer,
  calculationRange,
  newChosen,
  reorderedIds,
  summarizeNotes,
  type ChosenIndicator,
} from '../chart-engine/chart-indicators'
import { TIMEFRAME_SECONDS } from '../chart-engine/chart-timeframes'
import { DrawingLayer } from '../../drawings/components/drawing-layer'
import { ChartEventsList } from '../../events/components/chart-events-list'
import { IndicatorLegend } from './indicator-legend'
import { IndicatorMenu } from './indicator-menu'

export interface PriceChartProps {
  instrumentId: string
  symbol: string
  initialTimeframe?: ChartTimeframe
}

function statusText(snapshot: SessionSnapshot | null, result: MarketBarsResult | null): string {
  if (snapshot === null || snapshot.dataRequest === 'INITIAL_LOADING') return 'Loading chart data…'
  if (snapshot.dataRequest === 'SWITCHING_TIMEFRAME') return 'Loading…'
  if (snapshot.error !== null) return 'The chart data could not be loaded. Nothing was changed.'
  if (result?.unavailableReason) {
    return 'No stored market data exists for this instrument and timeframe yet.'
  }
  if (snapshot.barCount === 0) return 'No bars in this range.'
  return `${snapshot.barCount.toLocaleString()} bars`
}

export function PriceChart({
  instrumentId,
  symbol,
  initialTimeframe = '1D',
}: PriceChartProps): JSX.Element {
  const container = useRef<HTMLDivElement | null>(null)
  const controllerRef = useRef<LwcChartController | null>(null)
  // the same controller and container, as state, so the drawing layer re-renders once they exist
  const [drawingPort, setDrawingPort] = useState<LwcChartController | null>(null)
  const [chartHost, setChartHost] = useState<HTMLDivElement | null>(null)
  const [palette, setPalette] = useState<readonly string[]>([])
  const sessionRef = useRef<ChartSession | null>(null)
  const [timeframe, setTimeframe] = useState<ChartTimeframe>(initialTimeframe)
  // what the chart is showing right now, for the range callback below (which outlives a render)
  const identityRef = useRef({ instrumentId, symbol, timeframe })
  const [snapshot, setSnapshot] = useState<SessionSnapshot | null>(null)
  const [result, setResult] = useState<MarketBarsResult | null>(null)
  const [loaded, setLoaded] = useState<{ startNs: bigint; endNs: bigint } | null>(null)
  const registry = useIndicatorRegistry()
  // M6.191: the choice persists server-side so it follows the user across reloads and devices; if
  // that fails, indicators still work for this session, they are just not saved (never silently
  // dropped from the chart itself).
  const layout = useIndicatorLayout()
  const [localChosen, setLocalChosen] = useState<ChosenIndicator[]>([])
  const chosen: ChosenIndicator[] =
    layout.state.kind === 'READY' ? layout.state.instances : localChosen

  // one canvas + session for the component's lifetime
  useEffect(() => {
    const element = container.current
    if (element === null) return undefined
    let session: ChartSession | null = null
    const colors = resolveChartColors(element)
    const controller = new LwcChartController(element, colors, (report) => {
      void session?.onVisibleRange(report)
      // M10.14: the assistant is told what the chart shows, as a claim the server will check
      const shown = identityRef.current
      setAiChartContext({
        instrumentId: shown.instrumentId,
        symbol: shown.symbol,
        timeframeLabel: shown.timeframe,
        timeframeSeconds: TIMEFRAME_SECONDS[shown.timeframe],
        visibleFrom: nsToIso(report.range.fromNs),
        visibleTo: nsToIso(report.range.toNs),
        sessionMode: 'REGULAR_ONLY',
        scaleMode: 'PRICE',
      })
    })
    setPalette(colors.palette)
    session = new ChartSession(
      controller,
      createFetchBars({
        get: (params, signal) => fetchMarketBars(params, signal),
        onResult: (latest) => setResult(latest),
      }),
    )
    sessionRef.current = session
    controllerRef.current = controller
    setDrawingPort(controller)
    setChartHost(element as HTMLDivElement)
    const unsubscribe = session.onChange(() => {
      setSnapshot(session?.snapshot() ?? null)
      setLoaded(session?.loadedRange() ?? null)
    })
    return () => {
      unsubscribe()
      session?.destroy()
      controller.dispose()
      sessionRef.current = null
      controllerRef.current = null
      setDrawingPort(null)
      setChartHost(null)
    }
  }, [])

  // a new instrument or timeframe is a new identity for the same session
  useEffect(() => {
    void sessionRef.current?.load({ instrumentId, timeframe, session: 'REGULAR_ONLY' })
  }, [instrumentId, timeframe])

  // the assistant hears of this chart only while it is on screen and only for the identity it
  // shows: a change of instrument or timeframe withdraws the old claim until the new range is known
  useEffect(() => {
    identityRef.current = { instrumentId, symbol, timeframe }
    setAiChartContext(null)
  }, [instrumentId, symbol, timeframe])
  useEffect(() => () => setAiChartContext(null), [])

  // Indicators calculate over exactly the span the chart holds, plus a preroll for long lookbacks.
  // A hidden instance keeps its parameters and stays in the list, but is not requested: nothing is
  // calculated for what is not drawn (M6.157).
  const definitions = registry.data?.indicators ?? null
  const params = useMemo(() => {
    const visible = chosen.filter((c) => c.visible)
    if (loaded === null || definitions === null || visible.length === 0) return null
    const byId = new Map(definitions.map((d) => [d.indicator_id, d]))
    const preroll = Math.max(
      0,
      ...visible.map((c) => byId.get(c.indicatorId)?.recommended_preroll ?? 0),
    )
    const range = calculationRange(loaded, TIMEFRAME_SECONDS[timeframe], preroll)
    return {
      instrumentId,
      timeframe,
      ...range,
      indicators: visible.map((c) => ({
        instance_id: c.instanceId,
        indicator_id: c.indicatorId,
        parameters: c.parameters,
      })),
    }
  }, [loaded, chosen, definitions, instrumentId, timeframe])
  const calculation = useIndicatorCalculation(params)
  const layer = useMemo(
    () =>
      definitions === null || calculation.data === undefined
        ? { plots: [], notes: [] }
        : buildIndicatorLayer(
            chosen,
            calculation.data.series,
            definitions,
            loaded === null ? null : Number(loaded.startNs / 1_000_000_000n),
          ),
    [chosen, definitions, calculation.data, loaded],
  )
  useEffect(() => {
    controllerRef.current?.setIndicators(layer.plots)
  }, [layer])
  const unavailable = calculation.data?.unavailable_reason ?? null

  // M9.25: events marked at the moment this app first knew of them. A failed request just means no
  // markers: the chart itself is unaffected.
  const chartEvents = useChartEvents(instrumentId).data
  useEffect(() => {
    controllerRef.current?.setEventMarkers(
      (chartEvents ?? []).map((event) => ({
        id: event.event_id,
        availableAt: event.first_public_observed_at,
      })),
    )
  }, [chartEvents, drawingPort])

  return (
    <div className="flex flex-col gap-2">
      <div role="group" aria-label={`Timeframe for ${symbol}`} className="flex flex-wrap gap-1">
        {CHART_TIMEFRAMES.map((option) => (
          <button
            key={option}
            type="button"
            aria-pressed={option === timeframe}
            onClick={() => setTimeframe(option)}
            className={`tp-target rounded-tp-md border px-3 text-sm font-semibold ${
              option === timeframe
                ? 'border-tp-accent bg-tp-accent text-tp-on-accent'
                : 'border-tp-line-strong bg-tp-surface text-tp-text'
            }`}
          >
            {option}
          </button>
        ))}
      </div>
      <IndicatorMenu
        registry={definitions}
        chosen={chosen}
        notes={[
          ...summarizeNotes(layer.notes),
          ...(unavailable === null ? [] : [{ instanceId: 'source', message: unavailable }]),
          ...(calculation.isError
            ? [{ instanceId: 'error', message: 'Indicators could not be calculated.' }]
            : []),
          ...(layout.conflictNote === null
            ? []
            : [{ instanceId: 'layout', message: layout.conflictNote }]),
          ...(layout.state.kind === 'UNAVAILABLE'
            ? [
                {
                  instanceId: 'layout',
                  message: 'Indicator choices could not be saved this session.',
                },
              ]
            : []),
        ]}
        loading={calculation.isFetching}
        disabled={layout.state.kind === 'LOADING'}
        onAdd={(definition) => {
          const fallback = newChosen(definition)
          if (layout.state.kind === 'UNAVAILABLE') {
            setLocalChosen((current) => [...current, fallback])
          } else {
            layout.add(definition.indicator_id, fallback.parameters)
          }
        }}
        onUpdate={(id, parameters) => {
          if (layout.state.kind === 'UNAVAILABLE') {
            setLocalChosen((current) =>
              current.map((c) => (c.instanceId === id ? { ...c, parameters } : c)),
            )
          } else {
            layout.update(id, parameters)
          }
        }}
        onToggleVisible={(id, visible) => {
          if (layout.state.kind === 'UNAVAILABLE') {
            setLocalChosen((current) =>
              current.map((c) => (c.instanceId === id ? { ...c, visible } : c)),
            )
          } else {
            layout.toggleVisible(id, visible)
          }
        }}
        onUpdateStyle={(id, style) => {
          if (layout.state.kind === 'UNAVAILABLE') {
            setLocalChosen((current) =>
              current.map((c) => (c.instanceId === id ? { ...c, style } : c)),
            )
          } else {
            layout.updateStyle(id, style)
          }
        }}
        onReorder={(id, direction) => {
          const index = chosen.findIndex((c) => c.instanceId === id)
          if (index === -1) return
          const ids = reorderedIds(chosen, id, direction === 'up' ? index - 1 : index + 1)
          if (layout.state.kind === 'UNAVAILABLE') {
            setLocalChosen((current) => {
              const byId = new Map(current.map((c) => [c.instanceId, c]))
              return ids.flatMap((instanceId) => byId.get(instanceId) ?? [])
            })
          } else {
            layout.reorder(ids)
          }
        }}
        onRemove={(id) => {
          if (layout.state.kind === 'UNAVAILABLE') {
            setLocalChosen((current) => current.filter((c) => c.instanceId !== id))
          } else {
            layout.remove(id)
          }
        }}
      />
      <DrawingLayer
        port={drawingPort}
        container={chartHost}
        instrumentId={instrumentId}
        timeframeSeconds={TIMEFRAME_SECONDS[timeframe]}
      />
      <IndicatorLegend
        plots={layer.plots}
        palette={palette}
        crosshair={drawingPort}
        reserveSpace={chosen.some((c) => c.visible)}
      />
      <div
        ref={container}
        role="group"
        aria-label={`Price chart for ${symbol}, ${timeframe} candles`}
        tabIndex={0}
        className="h-[420px] w-full overflow-hidden rounded-tp-md border border-tp-line focus-visible:outline-2 focus-visible:outline-tp-accent"
      />
      <p role="status" className="text-sm text-tp-text-2">
        {statusText(snapshot, result)}
        {result?.source
          ? ` · source ${result.source.providerId} (${result.source.quality.toLowerCase()})`
          : ''}
      </p>
      <ChartEventsList events={chartEvents ?? []} instrumentId={instrumentId} />
    </div>
  )
}
