import { useSyncExternalStore } from 'react'
import type { ChartPriceScaleMode, ChartSessionMode } from '../chart/chart-engine/chart.types'

// What the open chart shows, published by the chart and read by the assistant panel (M10.14-M10.15).
// It is a CLAIM the page makes: the server checks the instrument and clamps the range before the
// assistant hears of it. Only the chart writes it, and only while it is on screen; leaving the page
// (or changing instrument or timeframe) clears it, so the panel never sends a chart that is gone.

export interface AiChartContext {
  instrumentId: string
  symbol: string
  timeframeLabel: string
  timeframeSeconds: number
  visibleFrom: string // ISO UTC
  visibleTo: string // ISO UTC
  sessionMode: ChartSessionMode
  scaleMode: ChartPriceScaleMode
}

let current: AiChartContext | null = null
const listeners = new Set<() => void>()

export function setAiChartContext(next: AiChartContext | null): void {
  if (current === next) return
  current = next
  for (const listener of listeners) listener()
}

export function getAiChartContext(): AiChartContext | null {
  return current
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useAiChartContext(): AiChartContext | null {
  return useSyncExternalStore(subscribe, getAiChartContext, getAiChartContext)
}

/** Nanoseconds since the epoch (as the chart reports its range) as an ISO UTC moment. */
export function nsToIso(ns: bigint): string {
  return new Date(Number(ns / 1_000_000n)).toISOString()
}
