// M5.119-M5.122 (05-B9): the chart of a dated reference series (an ECB rate): one LINE of one value
// per observation DATE. No candles, no volume, no session, no timeframe, no live badge: a reference
// rate is not a market price, and drawing it as O=H=L=C would invent market structure.
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { useOnThemeChange } from '../../../hooks/use-theme-change'
import { imageFileName, saveCanvasImage } from '../../../lib/save-canvas-image'
import {
  useReferenceObservations,
  useReferenceSeries,
} from '../../../services/reference-data.service'
import { keyboardIntent, moveFocusIndex } from '../chart-engine/chart-accessibility'
import { referenceLegend, referenceToLinePoints } from '../chart-engine/chart-mode'
import { scaleModeAvailability } from '../chart-engine/chart-price-format'
import { sourceDetails, sourceHeadline } from '../chart-engine/chart-status'
import { resolveChartColors } from '../chart-engine/chart-colors'
import { LwcLineController } from '../chart-engine/lwc-controller'
import {
  findSeries,
  observationsToPoints,
  referenceLinkFor,
} from '../chart-engine/reference-series'

export interface ReferenceChartProps {
  symbol: string
  instrumentType: string
  // said when the series is not stored; null leaves the plain sentence
  missing?: ReactNode
}

const KEYS_HELP =
  'Use Left and Right to move between observations, Page Up and Page Down for larger jumps, Home and End for the first and last, plus and minus to zoom, and Enter or Space to read the current one.'

function Notice({ children }: { children: string }): JSX.Element {
  return (
    <p role="status" className="rounded-tp-md border border-tp-line p-3 text-sm text-tp-text-2">
      {children}
    </p>
  )
}

export function ReferenceChart({
  symbol,
  instrumentType,
  missing = null,
}: ReferenceChartProps): JSX.Element {
  const link = referenceLinkFor(instrumentType, symbol)
  const seriesList = useReferenceSeries(link !== null)
  const series = useMemo(
    () =>
      link === null || seriesList.data === undefined ? null : findSeries(seriesList.data, link),
    [link, seriesList.data],
  )
  const observations = useReferenceObservations(series?.seriesId ?? null)

  if (link === null) {
    return (
      <Notice>
        No dated reference series is linked to this instrument, so there is nothing to draw.
      </Notice>
    )
  }
  if (seriesList.isPending) return <Notice>Loading reference data…</Notice>
  if (seriesList.isError) {
    return <Notice>The reference data could not be loaded. Nothing was changed.</Notice>
  }
  if (series === null) {
    if (missing !== null) return <>{missing}</>
    return <Notice>This reference series is not in the data store.</Notice>
  }
  if (observations.isPending) return <Notice>Loading reference data…</Notice>
  if (observations.isError || observations.data === undefined) {
    return <Notice>The reference data could not be loaded. Nothing was changed.</Notice>
  }
  return (
    <ReferenceLine
      symbol={symbol}
      providerId={series.providerId}
      points={observationsToPoints(observations.data.observations)}
      note={observations.data.note}
    />
  )
}

interface ReferenceLineProps {
  symbol: string
  providerId: string
  points: ReturnType<typeof observationsToPoints>
  note: string
}

function ReferenceLine({ symbol, providerId, points, note }: ReferenceLineProps): JSX.Element {
  const container = useRef<HTMLDivElement | null>(null)
  const controllerRef = useRef<LwcLineController | null>(null)
  const [controller, setController] = useState<LwcLineController | null>(null)
  const [scale, setScale] = useState<'PRICE' | 'LOG'>('PRICE')
  const [hovered, setHovered] = useState<string | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const position = useRef<number | null>(null)
  const regionId = useId()
  const headline = sourceHeadline(providerId, null)

  // a day with no published value is absent from the line (never a zero, never carried forward)
  const linePoints = useMemo(() => {
    try {
      return referenceToLinePoints(points)
    } catch {
      return null // a date or value the line cannot honestly show: nothing is drawn
    }
  }, [points])
  const availability = scaleModeAvailability(
    'LOG',
    (linePoints ?? []).map((point) => point.value.toString()),
  )
  const logUsable = availability.enabled
  const effectiveScale = scale === 'LOG' && !logUsable ? 'PRICE' : scale

  useEffect(() => {
    const element = container.current
    if (element === null) return undefined
    const created = new LwcLineController(element, resolveChartColors(element))
    controllerRef.current = created
    setController(created)
    return () => {
      created.dispose()
      controllerRef.current = null
      setController(null)
    }
  }, [])
  useOnThemeChange(() => {
    const element = container.current
    if (element !== null) controllerRef.current?.applyColors(resolveChartColors(element))
  })
  useEffect(() => {
    controller?.setPoints(linePoints ?? [])
  }, [controller, linePoints])
  useEffect(() => {
    controller?.setScaleMode(effectiveScale)
  }, [controller, effectiveScale])
  useEffect(() => {
    if (controller === null) return undefined
    return controller.subscribeCrosshair(setHovered)
  }, [controller])

  // the legend reads the observations themselves: the hovered date, else the newest
  const source =
    hovered === null ? points[points.length - 1] : points.find((p) => p.date === hovered)
  const legend = source === undefined ? null : referenceLegend(source, headline)

  const first = points[0]
  const last = points[points.length - 1]
  const summary =
    first === undefined || last === undefined
      ? `${symbol} reference rate. No observations are stored. Source: ${headline}.`
      : `${symbol} reference rate, one value per day. ${points.length} observations from ${first.date} to ${last.date}. Latest ${last.date}: ${last.value ?? 'no value published'}. Source: ${headline}.`

  const say = useCallback((message: string): void => {
    setAnnouncement((previous) => (previous === message ? `${message}\u00a0` : message))
  }, [])

  const onKeyDown = (event: KeyboardEvent<HTMLElement>): void => {
    if (controller === null) return
    const intent = keyboardIntent(event)
    if (intent === null) return
    event.preventDefault()
    if (intent.type === 'zoom') {
      controller.zoom(intent.direction)
      say(intent.direction === 'in' ? 'Zoomed in' : 'Zoomed out')
      return
    }
    const count = controller.pointCount()
    if (intent.type === 'read') {
      const point = position.current === null ? null : controller.pointAtIndex(position.current)
      say(point === null ? summary : `${point.time}: ${point.value}`)
      return
    }
    if (count === 0) {
      say('No observations are loaded.')
      return
    }
    const next = moveFocusIndex(position.current ?? count - 1, intent, count)
    position.current = next
    controller.ensureVisible(next)
    controller.highlightPoint(next)
    const point = controller.pointAtIndex(next)
    say(point === null ? summary : `${point.time}: ${point.value}`)
  }

  if (linePoints === null) {
    return <Notice>These reference values cannot be drawn faithfully, so nothing is shown.</Notice>
  }
  return (
    <div data-plain className="flex flex-col gap-2">
      <ul aria-label="Data source" className="flex flex-wrap items-center gap-1">
        <li
          className="inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 py-0.5 text-xs font-semibold text-tp-text"
          title={sourceDetails(providerId, null)}
        >
          {headline}
        </li>
        <li className="inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 py-0.5 text-xs font-semibold text-tp-text">
          Dated reference values
        </li>
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label={`Price scale for ${symbol}`} className="flex gap-1">
          {(['PRICE', 'LOG'] as const).map((mode) => {
            const disabled = mode === 'LOG' && !logUsable
            const reason = disabled ? availability.reason : null
            return (
              <button
                key={mode}
                type="button"
                aria-pressed={effectiveScale === mode}
                disabled={disabled}
                title={reason ?? undefined}
                aria-description={reason ?? undefined}
                onClick={() => setScale(mode)}
                className={`tp-target rounded-tp-md border px-3 text-sm font-semibold ${
                  effectiveScale === mode
                    ? 'border-tp-accent bg-tp-accent text-tp-on-accent'
                    : 'border-tp-line-strong bg-tp-surface text-tp-text'
                } disabled:cursor-not-allowed disabled:opacity-50`}
              >
                {mode === 'PRICE' ? 'Price' : 'Log'}
              </button>
            )
          })}
        </div>
        <button
          type="button"
          onClick={() => controllerRef.current?.resetView()}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-sm font-semibold text-tp-text"
        >
          Reset view
        </button>
        <button
          type="button"
          onClick={() =>
            void saveCanvasImage(
              controllerRef.current?.takeScreenshot() ?? null,
              imageFileName(symbol, 'reference', new Date()),
            )
          }
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-sm font-semibold text-tp-text"
        >
          Save image
        </button>
      </div>
      <div
        role="group"
        aria-label="Reference value"
        className="min-h-6 text-sm tabular-nums text-tp-text-2"
      >
        {legend === null ? (
          '—'
        ) : (
          <>
            <span className="text-tp-text">{legend.primary}</span> <span>{legend.secondary}</span>
          </>
        )}
      </div>
      <div
        ref={container}
        role="region"
        aria-label={`${symbol} reference rate line chart`}
        aria-describedby={`${regionId}-description`}
        tabIndex={0}
        onKeyDown={onKeyDown}
        onBlur={() => {
          position.current = null
          controllerRef.current?.highlightPoint(null)
        }}
        className="h-[420px] w-full overflow-hidden rounded-tp-md border border-tp-line focus-visible:outline-2 focus-visible:outline-tp-accent"
      />
      <p id={`${regionId}-description`} className="sr-only">
        {summary} {KEYS_HELP}
      </p>
      <div role="status" aria-live="polite" className="sr-only">
        {announcement}
      </div>
      <p className="text-sm text-tp-text-2">
        {points.length === 0
          ? 'No observations are stored for this series.'
          : `${points.length.toLocaleString()} observations`}
        {' · '}
        {note}
      </p>
    </div>
  )
}
