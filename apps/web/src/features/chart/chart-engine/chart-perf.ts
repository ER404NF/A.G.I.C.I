// M5.184 (05-B12): local timing of the chart's own work, for the benchmark. Nothing leaves the
// browser and nothing is recorded unless a benchmark switches it on (`__TP_CHART_PERF__`), because
// the browser keeps every measure it is given: a chart that recorded every live update for a week
// would be a memory leak. Off, `timed` is one property read and the call itself.

const FLAG = '__TP_CHART_PERF__'
const PREFIX = 'tp-chart:'

function enabled(): boolean {
  return (globalThis as Record<string, unknown>)[FLAG] === true
}

export function timed<T>(name: string, work: () => T): T {
  if (!enabled() || typeof performance === 'undefined' || performance.measure === undefined) {
    return work()
  }
  const start = performance.now()
  try {
    return work()
  } finally {
    performance.measure(`${PREFIX}${name}`, { start, end: performance.now() })
  }
}

export const CHART_PERF_FLAG = FLAG
export const CHART_PERF_PREFIX = PREFIX
