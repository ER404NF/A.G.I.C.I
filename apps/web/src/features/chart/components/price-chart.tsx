// M5: the price chart for ONE instrument. It owns the canvas lifecycle and nothing else: data rules
// live in `ChartSession`, drawing calls in `LwcChartController`. A timeframe button changes the
// identity the session loads; the session drops any answer that arrives for an older identity.
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type JSX,
  type ReactNode,
} from 'react'
import { useMarketSubscription, useMarketSubscriptionState } from '../../../api/use-market-socket'
import { useChartEvents } from '../../../services/events.service'
import { nsToIso, setAiChartContext } from '../../ai/chart-context'
import {
  fetchMarketBars,
  useChartFreshness,
  useSourceHistoryLimits,
  type MarketBarsResult,
} from '../../../services/market-data.service'
import { useIndicatorCalculation, useIndicatorRegistry } from '../../../services/indicators.service'
import { useLiveIndicators } from './use-live-indicators'
import { useIndicatorLayout } from '../../../services/indicator-layouts.service'
import { useMediaQuery } from '../../../hooks/use-media-query'
import { loadChartPreferencesRaw } from '../../../lib/ui-preferences'
import { imageFileName, saveCanvasImage } from '../../../lib/save-canvas-image'
import { useOnThemeChange } from '../../../hooks/use-theme-change'
import type {
  ChartPriceScaleMode,
  ChartSessionMode,
  ChartTimeframe,
  DisplayTimezoneMode,
} from '../chart-engine/chart.types'
import {
  allScaleAvailability,
  effectiveSessionMode,
  usableScaleMode,
} from '../chart-engine/chart-controls-model'
import { exchangeZoneFor, formatChartTime, resolveDisplayZone } from '../chart-engine/chart-time'
import {
  assetClassOf,
  loadChartPreferences,
  rememberTimeframe,
  updateChartPreferences,
} from '../state/chart-preferences'
import type { ChartRouteState } from '../state/chart-route-state'
import {
  chartBanner,
  freshnessChip,
  lifecycleBadge,
  realGapCount,
  sourceBadge,
  timeframeChoices,
} from '../chart-engine/chart-badges'
import { belongsToChart, liveBarFromEvent, liveNotice, wantsLive } from '../chart-engine/chart-live'
import {
  KEYBOARD_INSTRUCTIONS,
  chartAriaLabel,
  chartSummary,
} from '../chart-engine/chart-accessibility'
import { createPriceFormatter } from '../chart-engine/chart-price-format'
import { epochNsToChartSeconds } from '../chart-engine/chart-time'
import { ChartControls } from './chart-controls'
import { useChartKeyboard } from './use-chart-keyboard'
import { ChartStatusBar } from './chart-status-bar'
import { createFetchBars } from '../chart-engine/chart-bars-fetcher'
import { ChartSession, type SessionSnapshot } from '../chart-engine/chart-session'
import { CHART_TIMEFRAMES } from '../chart-engine/chart-timeframes'
import { resolveChartColors } from '../chart-engine/chart-colors'
import { LwcChartController } from '../chart-engine/lwc-controller'
import {
  buildIndicatorLayer,
  stableCalculationEnd,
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
import { indicatorSentence } from '../chart-engine/indicator-legend'
import { OhlcvLegend } from './ohlcv-legend'
import { HistoryLoader } from './history-loader'
import { IndicatorMenu } from './indicator-menu'

// M5.69-M5.70 (05-B15): after the first load the chart shows about this many of the latest bars
// (M5.39: ~100-150 on a desktop, ~60-100 on a phone), not every year it holds.
export const INITIAL_VISIBLE_BARS_DESKTOP = 120
export const INITIAL_VISIBLE_BARS_MOBILE = 80

function hasStoredVolumeChoice(): boolean {
  const raw = loadChartPreferencesRaw()
  return (
    typeof raw === 'object' &&
    raw !== null &&
    typeof (raw as Record<string, unknown>).showVolume === 'boolean'
  )
}

export interface PriceChartProps {
  instrumentId: string
  symbol: string
  initialTimeframe?: ChartTimeframe
  // what the instrument is, for the session control and the exchange time zone
  instrumentType?: string
  venueMic?: string | null
  // the instrument's lifecycle status (ACTIVE, ...), for the lifecycle badge
  instrumentStatus?: string | null
  // M5.77 (05-B6): choices carried by the URL, and a way to write explicit changes back to it
  route?: ChartRouteState
  onRouteChange?: (change: Partial<ChartRouteState>) => void
  // why no price can arrive (the key it needs). It takes the place of an empty chart; bars that
  // are already stored stay on screen.
  locked?: ReactNode
}

function statusText(snapshot: SessionSnapshot | null, result: MarketBarsResult | null): string {
  if (snapshot === null || snapshot.dataRequest === 'INITIAL_LOADING') return 'Loading chart data…'
  if (snapshot.dataRequest === 'SWITCHING_TIMEFRAME') return 'Loading…'
  if (snapshot.error !== null) return 'The chart data could not be loaded. Nothing was changed.'
  if (result?.notice && snapshot.barCount === 0) return 'No candles to show.' // the banner says why
  if (result?.unavailableReason) {
    return 'There is no price data for this instrument and timeframe yet.'
  }
  if (snapshot.barCount === 0) return 'No bars in this range.'
  return `${snapshot.barCount.toLocaleString()} bars`
}

export function PriceChart({
  instrumentId,
  symbol,
  initialTimeframe = '1D',
  instrumentType = 'EQUITY_COMMON',
  venueMic = null,
  instrumentStatus = null,
  route,
  onRouteChange,
  locked = null,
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
  const compact = useMediaQuery('(max-width: 639px)')
  // M5.78 (05-B6): the route first, then what was last chosen on this device, then the defaults
  const [preferences] = useState(loadChartPreferences)
  const [scaleChoice, setScaleChoice] = useState<ChartPriceScaleMode>(
    route?.scale ?? preferences.scaleMode,
  )
  // M5.92 (05-B10): on a phone the volume strip is hidden until the person asks for it, because
  // the price needs the room; once they choose, the choice is theirs on every screen
  const [volumeChoice, setVolumeChoice] = useState<boolean | null>(() =>
    hasStoredVolumeChoice() ? preferences.showVolume : null,
  )
  const showVolume = volumeChoice ?? !compact
  const [sessionChoice, setSessionChoice] = useState<ChartSessionMode>(
    route?.session ?? preferences.sessionMode,
  )
  const [zoneMode, setZoneMode] = useState<DisplayTimezoneMode>(preferences.displayTimezone)
  const sessionMode = effectiveSessionMode(instrumentType, sessionChoice)
  const identityRef = useRef({
    instrumentId,
    symbol,
    timeframe,
    sessionMode,
    scaleMode: scaleChoice,
  })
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
        sessionMode: shown.sessionMode,
        scaleMode: shown.scaleMode,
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
    void sessionRef.current?.load({ instrumentId, timeframe, session: sessionMode })
  }, [instrumentId, timeframe, sessionMode])

  // the assistant hears of this chart only while it is on screen and only for the identity it
  // shows: a change of instrument or timeframe withdraws the old claim until the new range is known
  useEffect(() => {
    identityRef.current = { instrumentId, symbol, timeframe, sessionMode, scaleMode: scaleChoice }
    setAiChartContext(null)
  }, [instrumentId, symbol, timeframe, sessionMode, scaleChoice])
  useEffect(() => () => setAiChartContext(null), [])

  // M5.52-M5.54, M5.35 (05-B5): what the server says about the source and its freshness, and which
  // timeframes that source can fill
  const freshnessQuery = useChartFreshness(instrumentId)
  const limits = useSourceHistoryLimits()
  const choices = timeframeChoices(
    CHART_TIMEFRAMES,
    result?.source ? limits.data?.intradayDaysByProvider.get(result.source.providerId) : null,
  )
  const banner = chartBanner({
    result,
    barCount: snapshot?.barCount ?? 0,
    loading:
      snapshot === null ||
      snapshot.dataRequest === 'INITIAL_LOADING' ||
      snapshot.dataRequest === 'SWITCHING_TIMEFRAME' ||
      snapshot.dataRequest === 'SWITCHING_INSTRUMENT',
    failed: snapshot?.error != null,
    instrumentStatus,
  })

  // M5.70-M5.75, M5.150, M5.157-M5.159 (05-B7): bars arrive through the app's own socket, shared and
  // reference-counted with every other consumer. An instrument that is not active asks for none.
  const liveWanted = wantsLive(instrumentStatus)
  const timeframeSeconds = TIMEFRAME_SECONDS[timeframe]
  useMarketSubscription(liveWanted ? instrumentId : null, 'bar_1m', (event) => {
    const session = sessionRef.current
    if (session === null) return
    if (!belongsToChart(event, { instrumentId, timeframeSeconds, sessionMode })) return
    const bar = liveBarFromEvent(event)
    if (bar === null) return
    const outcome = session.onLive(event.instrument_id, bar)
    // an unknown older bar: never merge on a guess, load the chart again (a socket bar carries no
    // build id, so a lineage change reaches the chart through the reload, not through this path)
    if (outcome === 'reconcile') {
      void session.load({ instrumentId, timeframe, session: sessionMode })
    }
  })
  const liveState = useMarketSubscriptionState(liveWanted ? instrumentId : null, 'bar_1m')
  const notice = liveNotice({
    wanted: liveWanted,
    timeframeSeconds,
    outcome: liveState.outcome,
    status: liveState.status,
    stored: instrumentType !== 'FX_SPOT_PAIR',
  })
  // after a reconnect the server's latest state is folded in; nothing already loaded is erased
  const lastStatus = useRef(liveState.status)
  useEffect(() => {
    const before = lastStatus.current
    lastStatus.current = liveState.status
    if (before === 'reconnecting' && liveState.status === 'open') {
      void sessionRef.current?.catchUp()
    }
  }, [liveState.status])

  // M5.164 (05-B14): the zone changes labels only
  const displayZone = resolveDisplayZone({
    mode: zoneMode,
    exchangeZone: exchangeZoneFor(venueMic, instrumentType),
  })
  // M5.52: a stale or offline badge says when the newest value arrived: the moment the server's answer
  // was received, less the age the server reported for it
  const aged = freshnessQuery.data?.ageSeconds ?? null
  const lastUpdateText =
    aged === null
      ? null
      : formatChartTime(
          Math.floor(freshnessQuery.dataUpdatedAt / 1000 - aged),
          displayZone,
          'dateTime',
        )
  // M5.195 (05-B18): a theme change restyles the same chart through applyOptions; the chart is not
  // rebuilt, so the viewport, the scale mode, the indicators and the drawings all stay
  useOnThemeChange(() => {
    const element = container.current
    if (element === null) return
    const colors = resolveChartColors(element)
    controllerRef.current?.applyColors(colors)
    setPalette(colors.palette)
  })

  // M5.87-M5.91, M5.199-M5.203 (05-B8): the region around the canvas is focusable, speaks a summary,
  // answers the keys, and (for people who ask for less motion) drops touch inertia
  const regionId = useId()
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)')
  useEffect(() => {
    controllerRef.current?.setReducedMotion(reducedMotion)
  }, [reducedMotion, drawingPort])
  const priceFormat = useCallback(
    () => createPriceFormatter({ instrumentType }, drawingPort?.heldCloses() ?? []),
    [instrumentType, drawingPort],
  )
  const summary = useMemo(() => {
    const count = drawingPort?.barCount() ?? 0
    const first = count === 0 ? null : drawingPort?.barAtIndex(0)
    const last = count === 0 ? null : drawingPort?.barAtIndex(count - 1)
    return chartSummary({
      symbol,
      timeframe,
      firstChartSeconds: first ? epochNsToChartSeconds(first.startNs) : null,
      lastChartSeconds: last ? epochNsToChartSeconds(last.startNs) : null,
      latestClose: last?.close ?? null,
      priceFormat: priceFormat(),
      zone: displayZone,
      sourceHeadline: sourceBadge(result?.source ?? null)?.headline ?? 'not available',
      knownGapCount: result === null ? 0 : realGapCount(result.coverage.gaps),
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the held bars change with the snapshot
  }, [drawingPort, snapshot, result, symbol, timeframe, displayZone, priceFormat])

  // M5.62 (05-B1): which scale modes make sense for the prices held now; a mode that stopped making
  // sense falls back to PRICE instead of failing
  const closes = useMemo(
    () => drawingPort?.heldCloses() ?? [],
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the held bars change with the snapshot
    [drawingPort, snapshot],
  )
  const scaleAvailability = useMemo(() => allScaleAvailability(closes), [closes])
  const scaleMode = usableScaleMode(scaleChoice, scaleAvailability)
  useEffect(() => {
    controllerRef.current?.setScaleMode(scaleMode)
  }, [scaleMode, drawingPort])
  useEffect(() => {
    controllerRef.current?.setVolumeVisible(showVolume)
  }, [showVolume, drawingPort])
  useEffect(() => {
    controllerRef.current?.setDisplayZone(displayZone)
  }, [displayZone, drawingPort])
  // M5.39 (05-B15): the first load of an identity shows the latest bars, once
  const framed = useRef<string | null>(null)
  useEffect(() => {
    const identity = `${instrumentId}|${timeframe}|${sessionMode}`
    if (snapshot === null || snapshot.barCount === 0 || framed.current === identity) return
    if (
      snapshot.dataRequest === 'INITIAL_LOADING' ||
      snapshot.dataRequest === 'SWITCHING_TIMEFRAME'
    ) {
      return
    }
    framed.current = identity
    controllerRef.current?.showLatestBars(
      compact ? INITIAL_VISIBLE_BARS_MOBILE : INITIAL_VISIBLE_BARS_DESKTOP,
      compact,
    )
  }, [snapshot, instrumentId, timeframe, sessionMode, compact])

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
      endNs: stableCalculationEnd(range.endNs), // live bars must not change the request (see there)
      indicators: visible.map((c) => ({
        instance_id: c.instanceId,
        indicator_id: c.indicatorId,
        parameters: c.parameters,
      })),
    }
  }, [loaded, chosen, definitions, instrumentId, timeframe])
  const calculation = useIndicatorCalculation(params, liveWanted)
  // M6.130: the same socket carries each new indicator value; the chart only merges what arrives
  const liveIndicators = useLiveIndicators({
    enabled: liveWanted && params !== null,
    instrumentId,
    timeframe,
    sessionPolicy: 'REGULAR_ONLY', // what the calculation above asks for
    instances: (params?.indicators ?? []).map((i) => ({
      instance_id: i.instance_id,
      indicator_id: i.indicator_id,
      parameters: i.parameters ?? {},
    })),
    calculationKey: ['indicators', 'calculate', params],
  })
  // M6.244-M6.245: while the calculation for a new instrument or timeframe loads, the query keeps
  // the previous answer to avoid a flash of empty; it is never DRAWN on a chart it does not belong to
  const held = calculation.data
  const current =
    held !== undefined && held.instrument_id === instrumentId && held.timeframe === timeframe
      ? held
      : undefined
  const layer = useMemo(
    () =>
      definitions === null || current === undefined
        ? { plots: [], notes: [] }
        : buildIndicatorLayer(
            chosen,
            current.series,
            definitions,
            loaded === null ? null : Number(loaded.startNs / 1_000_000_000n),
          ),
    [chosen, definitions, current, loaded],
  )
  useEffect(() => {
    controllerRef.current?.setIndicators(layer.plots)
  }, [layer])
  const unavailable = current?.unavailable_reason ?? null

  // M6.274: the textual summary and the keyboard reading of a bar carry the indicator values too
  const indicatorsAt = useCallback(
    (chartSeconds: number) => indicatorSentence(layer.plots, chartSeconds),
    [layer],
  )
  const fullSummary = useMemo(() => {
    const values = indicatorSentence(layer.plots, null)
    return values === '' ? summary : `${summary} ${values}`
  }, [summary, layer])
  const keyboard = useChartKeyboard({
    port: drawingPort,
    zone: displayZone,
    priceFormat,
    summary: fullSummary,
    indicators: indicatorsAt,
  })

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

  const empty = snapshot !== null && snapshot.dataRequest === 'IDLE' && snapshot.barCount === 0
  const showLocked = locked !== null && empty
  return (
    <>
      {showLocked && locked}
      <div data-plain hidden={showLocked} className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div role="group" aria-label={`Timeframe for ${symbol}`} className="flex flex-wrap gap-1">
            {CHART_TIMEFRAMES.map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={option === timeframe}
                disabled={!choices[option].enabled}
                title={choices[option].reason ?? undefined}
                aria-description={choices[option].reason ?? undefined}
                onClick={() => {
                  setTimeframe(option)
                  rememberTimeframe(assetClassOf(instrumentType), option)
                  onRouteChange?.({ timeframe: option })
                }}
                className={`tp-target rounded-tp-md border px-3 text-sm font-semibold ${
                  option === timeframe
                    ? 'border-tp-accent bg-tp-accent text-tp-on-accent'
                    : 'border-tp-line-strong bg-tp-surface text-tp-text'
                } disabled:cursor-not-allowed disabled:opacity-50`}
              >
                {option}
              </button>
            ))}
          </div>
          {snapshot?.follow === 'HISTORICAL_VIEW' && (
            <button
              type="button"
              onClick={() => sessionRef.current?.goToLatest()}
              className="tp-target rounded-tp-md border border-tp-accent px-3 text-sm font-semibold text-tp-text"
            >
              Go to latest
            </button>
          )}
          <ChartControls
            symbol={symbol}
            instrumentType={instrumentType}
            scaleMode={scaleMode}
            scaleAvailability={scaleAvailability}
            onScaleMode={(mode) => {
              setScaleChoice(mode)
              updateChartPreferences({ scaleMode: mode })
              onRouteChange?.({ scale: mode })
            }}
            showVolume={showVolume}
            onShowVolume={(show) => {
              setVolumeChoice(show)
              updateChartPreferences({ showVolume: show })
            }}
            sessionMode={sessionMode}
            onSessionMode={(mode) => {
              setSessionChoice(mode)
              updateChartPreferences({ sessionMode: mode })
              onRouteChange?.({ session: mode })
            }}
            zoneMode={zoneMode}
            onZoneMode={(mode) => {
              setZoneMode(mode)
              updateChartPreferences({ displayTimezone: mode })
            }}
            onReset={() => controllerRef.current?.resetView()}
            onSaveImage={() =>
              void saveCanvasImage(
                controllerRef.current?.takeScreenshot() ?? null,
                imageFileName(symbol, timeframe, new Date()),
              )
            }
          />
        </div>
        <ChartStatusBar
          source={sourceBadge(result?.source ?? null)}
          freshness={freshnessChip(freshnessQuery.data ?? null, lastUpdateText)}
          lifecycle={lifecycleBadge(instrumentStatus)}
          banner={banner}
          liveNotice={notice}
          onRetry={() =>
            void sessionRef.current?.load({ instrumentId, timeframe, session: sessionMode })
          }
        />
        {/* few or no stored bars: offer to fetch the past from the provider */}
        {snapshot !== null &&
          snapshot.dataRequest === 'IDLE' &&
          snapshot.barCount < 50 &&
          instrumentType !== 'FX_SPOT_PAIR' && // comes with its history; nothing of it may be stored
          locked === null && (
            <HistoryLoader
              key={`${instrumentId}|${timeframe}`}
              instrumentId={instrumentId}
              timeframe={timeframe}
              onLoaded={() =>
                void sessionRef.current?.load({ instrumentId, timeframe, session: sessionMode })
              }
            />
          )}
        <IndicatorMenu
          registry={definitions}
          chosen={chosen}
          notes={[
            ...summarizeNotes(layer.notes),
            ...(unavailable === null ? [] : [{ instanceId: 'source', message: unavailable }]),
            ...(calculation.isError
              ? [{ instanceId: 'error', message: 'Indicators could not be calculated.' }]
              : []),
            ...liveIndicators.notLive.map((item) => ({
              instanceId: `live-${item.instanceId}`,
              message: `An indicator is not updating live (${item.reason}); it refreshes when the chart is loaded again.`,
            })),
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
          layoutId={
            layout.state.kind === 'READY' && layout.state.layoutId !== ''
              ? layout.state.layoutId
              : null
          }
          chartSlotId={null}
          timeframeSeconds={TIMEFRAME_SECONDS[timeframe]}
        />
        <OhlcvLegend
          port={drawingPort}
          zone={displayZone}
          timeframeSeconds={TIMEFRAME_SECONDS[timeframe]}
          minDecimals={priceFormat().precision}
        />
        <IndicatorLegend
          priceDecimals={instrumentType.startsWith('FX_') ? priceFormat().precision : 2}
          plots={layer.plots}
          palette={palette}
          crosshair={drawingPort}
          reserveSpace={chosen.some((c) => c.visible)}
        />
        <div
          ref={container}
          role="region"
          aria-label={chartAriaLabel(symbol, timeframe)}
          aria-describedby={`${regionId}-description`}
          tabIndex={0}
          onKeyDown={keyboard.onKeyDown}
          onBlur={keyboard.onBlur}
          onDoubleClick={() => controllerRef.current?.resetView()}
          className="relative h-[420px] w-full overflow-hidden rounded-tp-md border border-tp-line focus-visible:outline-2 focus-visible:outline-tp-accent"
        />
        <p id={`${regionId}-description`} className="sr-only">
          {fullSummary} {KEYBOARD_INSTRUCTIONS}
        </p>
        <div role="status" aria-live="polite" className="sr-only">
          {keyboard.announcement}
        </div>
        <p role="status" className="text-sm text-tp-text-2">
          {statusText(snapshot, result)}
          {result?.source
            ? ` · source ${sourceBadge(result.source)?.headline ?? result.source.providerId} (${result.source.quality.toLowerCase().replaceAll('_', ' ')})`
            : ''}
        </p>
        <ChartEventsList events={chartEvents ?? []} instrumentId={instrumentId} />
      </div>
    </>
  )
}
