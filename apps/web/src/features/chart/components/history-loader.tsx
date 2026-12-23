import { useState, type JSX } from 'react'
import { loadHistory } from '../../../services/market-data.service'
import { TIMEFRAME_SECONDS } from '../chart-engine/chart-timeframes'
import type { ChartTimeframe } from '../chart-engine/chart.types'

// How far back one press reaches: a few hundred to a couple of thousand bars at each size.
const HISTORY_DAYS: Record<ChartTimeframe, number> = {
  '1m': 1,
  '5m': 5,
  '15m': 14,
  '30m': 30,
  '1h': 60,
  '4h': 180,
  '1D': 730,
}

type State = { kind: 'IDLE' } | { kind: 'LOADING' } | { kind: 'PROBLEM'; message: string }

export function HistoryLoader({
  instrumentId,
  timeframe,
  onLoaded,
}: {
  instrumentId: string
  timeframe: ChartTimeframe
  onLoaded: () => void
}): JSX.Element {
  const [state, setState] = useState<State>({ kind: 'IDLE' })

  async function load(): Promise<void> {
    setState({ kind: 'LOADING' })
    const end = new Date()
    const start = new Date(end.getTime() - HISTORY_DAYS[timeframe] * 86_400_000)
    try {
      const problem = await loadHistory({
        instrumentId,
        timeframeSeconds: TIMEFRAME_SECONDS[timeframe],
        start: start.toISOString(),
        end: end.toISOString(),
      })
      if (problem === null) {
        setState({ kind: 'IDLE' })
        onLoaded()
      } else {
        // some sources have no candles of this size, and the app does not build them yet
        const message = /unsupported timeframe/i.test(problem)
          ? `This source has no ${timeframe} history. Try 1h or 1D.`
          : problem
        setState({ kind: 'PROBLEM', message })
      }
    } catch {
      setState({ kind: 'PROBLEM', message: 'The history could not be loaded.' })
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <button
        type="button"
        disabled={state.kind === 'LOADING'}
        onClick={() => void load()}
        className="tp-target rounded-tp-md border border-tp-accent px-3 font-semibold text-tp-text disabled:cursor-wait disabled:opacity-50"
      >
        {state.kind === 'LOADING' ? 'Loading history…' : 'Load history'}
      </button>
      {state.kind === 'PROBLEM' && <span role="status">{state.message}</span>}
    </div>
  )
}
