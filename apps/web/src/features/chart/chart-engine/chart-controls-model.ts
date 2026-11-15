// M5.81-M5.83, M5.62 (05-B1, 05-B3): which choices the chart controls offer, as plain data.
import type { ChartPriceScaleMode, ChartSessionMode } from './chart.types'
import { scaleModeAvailability, type ScaleAvailability } from './chart-price-format'
import { defaultSessionMode } from './chart-timeframes'
import { chartModeFor } from './chart-mode'

export type SessionControl =
  // a market with a regular and an extended session: the person chooses
  | { kind: 'CHOICE'; modes: readonly ChartSessionMode[] }
  // crypto is always open, a reference series has dated observations, other venues show what the
  // source provides: nothing to choose, and the control says so instead of offering a fake switch
  | { kind: 'FIXED'; mode: ChartSessionMode }

export function sessionControlFor(instrumentType: string): SessionControl {
  const mode = defaultSessionMode(instrumentType)
  if (chartModeFor(instrumentType) === 'REFERENCE_LINE') {
    return { kind: 'FIXED', mode: 'REFERENCE_DAILY' }
  }
  if (mode === 'REGULAR_ONLY') return { kind: 'CHOICE', modes: ['REGULAR_ONLY', 'EXTENDED'] }
  return { kind: 'FIXED', mode }
}

// The mode to request: a stored preference counts only if this market offers it.
export function effectiveSessionMode(
  instrumentType: string,
  preferred: ChartSessionMode,
): ChartSessionMode {
  const control = sessionControlFor(instrumentType)
  if (control.kind === 'FIXED') return control.mode
  return control.modes.includes(preferred) ? preferred : (control.modes[0] ?? 'REGULAR_ONLY')
}

export const SCALE_MODES: readonly ChartPriceScaleMode[] = ['PRICE', 'LOG', 'PERCENT', 'INDEXED']

// Every mode against the prices the chart holds now (a log scale cannot show a zero).
export function allScaleAvailability(
  closes: readonly string[],
): Record<ChartPriceScaleMode, ScaleAvailability> {
  return {
    PRICE: scaleModeAvailability('PRICE', closes),
    LOG: scaleModeAvailability('LOG', closes),
    PERCENT: scaleModeAvailability('PERCENT', closes),
    INDEXED: scaleModeAvailability('INDEXED', closes),
  }
}

// A mode that has become unavailable falls back to PRICE (never an error, never a blank chart).
export function usableScaleMode(
  wanted: ChartPriceScaleMode,
  availability: Readonly<Record<ChartPriceScaleMode, ScaleAvailability>>,
): ChartPriceScaleMode {
  return availability[wanted].enabled ? wanted : 'PRICE'
}
