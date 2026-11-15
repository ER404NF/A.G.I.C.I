// Deterministic bar fixtures for the chart tests (M5.135). Synthetic: not provider data.
import type { CanonicalChartBar } from '../chart-engine/chart.types'

const NS = 1_000_000_000n
export const T0_SECONDS = 1_700_000_040 // 2023-11-14T22:14:00Z, minute-aligned

export function bar(
  minuteIndex: number,
  overrides: Partial<CanonicalChartBar> = {},
  timeframeSeconds = 60,
): CanonicalChartBar {
  const start = BigInt(T0_SECONDS + minuteIndex * timeframeSeconds) * NS
  return {
    startNs: start,
    endNs: start + BigInt(timeframeSeconds) * NS,
    open: '10.00',
    high: '12.00',
    low: '9.00',
    close: '11.00',
    volume: '100',
    revision: 1,
    settlementState: 'SETTLED_BY_POLICY',
    buildId: null,
    ...overrides,
  }
}

export function bars(count: number, from = 0): CanonicalChartBar[] {
  return Array.from({ length: count }, (_, i) => bar(from + i))
}
