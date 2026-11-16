// M7.3, M7.10: a drawing stores a canonical UTC nanosecond time, but the chart's horizontal axis is
// a sequence of BARS (weekends, holidays and overnight gaps take no width). This maps between the
// two over the bars the chart currently holds: a time becomes a fractional bar position (the chart
// library's "logical index") and back. Between two bars it interpolates linearly in time; beyond
// the first or last bar it extrapolates with the bar step, so a line anchored in the future still
// lands somewhere sensible. Pure: no library, no DOM.

export interface TimeAxis {
  barCount: number
  // fractional logical position of a time; can be negative or beyond the last bar
  logicalOf(timeNs: bigint): number
  // the time at a fractional logical position
  timeOf(logical: number): bigint
}

// Nanosecond gaps can exceed 2^53 (about 104 days), so every ratio goes through microseconds.
const NS_PER_US = 1_000n

function ratio(numerator: bigint, denominator: bigint): number {
  return Number(numerator / NS_PER_US) / Number(denominator / NS_PER_US)
}

function scaled(step: bigint, fraction: number): bigint {
  return BigInt(Math.round(fraction * Number(step / NS_PER_US))) * NS_PER_US
}

// `barStartsNs` must be sorted ascending with no duplicates; `stepNs` is the timeframe length and is
// used only outside the held range.
export function createTimeAxis(barStartsNs: readonly bigint[], stepNs: bigint): TimeAxis | null {
  const count = barStartsNs.length
  if (count === 0 || stepNs <= 0n) return null
  const first = barStartsNs[0]!
  const last = barStartsNs[count - 1]!

  // the greatest index whose start is <= time
  function floorIndex(time: bigint): number {
    let low = 0
    let high = count - 1
    while (low < high) {
      const middle = (low + high + 1) >> 1
      if (barStartsNs[middle]! <= time) low = middle
      else high = middle - 1
    }
    return low
  }

  return {
    barCount: count,
    logicalOf(timeNs) {
      if (timeNs <= first) return ratio(timeNs - first, stepNs)
      if (timeNs >= last) return count - 1 + ratio(timeNs - last, stepNs)
      const index = floorIndex(timeNs)
      const start = barStartsNs[index]!
      const next = barStartsNs[index + 1]!
      return index + ratio(timeNs - start, next - start)
    },
    timeOf(logical) {
      if (logical <= 0) return first + scaled(stepNs, logical)
      if (logical >= count - 1) return last + scaled(stepNs, logical - (count - 1))
      const index = Math.floor(logical)
      const start = barStartsNs[index]!
      const next = barStartsNs[index + 1]!
      return start + scaled(next - start, logical - index)
    },
  }
}
