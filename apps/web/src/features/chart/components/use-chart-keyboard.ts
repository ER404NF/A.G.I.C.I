// M5.89-M5.91, M5.199-M5.202 (05-B8): the keyboard side of the accessibility layer. The canvas is
// invisible to assistive technology, so the region around it takes the keys, moves a "reading"
// position over the loaded bars, and speaks what it lands on through a polite live region. Only
// what the person just did is spoken: streaming updates are never read out (M5.199). Tab is never
// handled, so the region is always left the way it was entered.
import { useCallback, useRef, useState, type KeyboardEvent } from 'react'
import type { CanonicalChartBar } from '../chart-engine/chart.types'
import {
  describeBar,
  keyboardIntent,
  moveFocusIndex,
  type KeyboardIntent,
} from '../chart-engine/chart-accessibility'
import type { PriceFormatConfig } from '../chart-engine/chart-price-format'
import { epochNsToChartSeconds } from '../chart-engine/chart-time'

export interface KeyboardPort {
  barCount(): number
  barAtIndex(index: number): CanonicalChartBar | null
  zoom(direction: 'in' | 'out'): void
  ensureVisible(index: number): void
  highlightBar(index: number | null): void
}

export interface ChartKeyboardOptions {
  port: KeyboardPort | null
  zone: string
  priceFormat: () => PriceFormatConfig
  // what Enter reads when no bar has been moved to yet
  summary: string
  // the indicator values at a bar, appended to what is read for it (M6.274); '' when none
  indicators?: (chartSeconds: number) => string
}

export interface ChartKeyboard {
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => void
  onBlur: () => void
  announcement: string
}

export function useChartKeyboard(options: ChartKeyboardOptions): ChartKeyboard {
  const { port, zone, priceFormat, summary, indicators } = options
  const position = useRef<number | null>(null)
  const [announcement, setAnnouncement] = useState('')

  // The same sentence twice in a row would not be spoken again; a trailing no-break space makes it
  // a different string without changing what is heard.
  const say = useCallback((message: string): void => {
    setAnnouncement((previous) => (previous === message ? `${message}\u00a0` : message))
  }, [])

  const describe = useCallback(
    (index: number): string | null => {
      const bar = port?.barAtIndex(index)
      if (bar === null || bar === undefined) return null
      const seconds = epochNsToChartSeconds(bar.startNs)
      const spoken = describeBar(bar, seconds, zone, priceFormat())
      const values = indicators?.(seconds) ?? ''
      return values === '' ? spoken : `${spoken}. ${values}`
    },
    [port, zone, priceFormat, indicators],
  )

  const apply = useCallback(
    (intent: KeyboardIntent): void => {
      if (port === null) return
      const count = port.barCount()
      switch (intent.type) {
        case 'zoom':
          port.zoom(intent.direction)
          say(intent.direction === 'in' ? 'Zoomed in' : 'Zoomed out')
          return
        case 'read': {
          const text = position.current === null ? null : describe(position.current)
          say(text ?? summary)
          return
        }
        default: {
          if (count === 0) {
            say('No bars are loaded.')
            return
          }
          const from = position.current ?? count - 1
          const next = moveFocusIndex(from, intent, count)
          position.current = next
          port.ensureVisible(next)
          port.highlightBar(next)
          say(describe(next) ?? summary)
        }
      }
    },
    [port, describe, say, summary],
  )

  const onKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>): void => {
      // keys typed into something inside the region (a drawing's text box, say) are not the chart's
      if (event.target !== event.currentTarget) return
      const intent = keyboardIntent(event)
      if (intent === null) return
      event.preventDefault() // arrows and space would otherwise scroll the page
      apply(intent)
    },
    [apply],
  )

  const onBlur = useCallback((): void => {
    position.current = null
    port?.highlightBar(null)
  }, [port])

  return { onKeyDown, onBlur, announcement }
}
