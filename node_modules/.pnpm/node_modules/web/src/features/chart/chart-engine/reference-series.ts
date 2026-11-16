// M5.119-M5.122 (05-B9): which dated reference series belongs to an instrument, and how its
// observations become the points of a line. Pure.
//
// The API links no instrument to a series, so the only link is the one the product itself writes:
// the ECB importer creates the instrument `EUR/<CCY>` and the series `EUR_<CCY>` (ECB provider).
// Anything else (a Treasury auction security, whose par-yield series are keyed by tenor, not by
// security) is NOT guessed at: the chart says there is no reference series to show.
import type {
  ReferenceObservation,
  ReferenceSeriesInfo,
} from '../../../services/reference-data.service'
import type { ReferencePoint } from './chart-mode'

export interface ReferenceLink {
  providerId: string
  seriesKey: string
}

const ECB_PAIR = /^EUR\/([A-Z]{3})$/

export function referenceLinkFor(instrumentType: string, symbol: string): ReferenceLink | null {
  if (instrumentType !== 'FX_REFERENCE_PAIR') return null
  const match = ECB_PAIR.exec(symbol)
  return match === null ? null : { providerId: 'ecb', seriesKey: `EUR_${match[1]}` }
}

export function findSeries(
  series: readonly ReferenceSeriesInfo[],
  link: ReferenceLink,
): ReferenceSeriesInfo | null {
  return (
    series.find((s) => s.providerId === link.providerId && s.seriesKey === link.seriesKey) ?? null
  )
}

// One point per observation DATE. When a value was revised the API lists both revisions; the
// highest revision of a date is the one drawn (the older stays in the store). A date is never
// turned into an invented timestamp.
export function observationsToPoints(
  observations: readonly ReferenceObservation[],
): ReferencePoint[] {
  const latest = new Map<string, ReferenceObservation>()
  for (const observation of observations) {
    const held = latest.get(observation.date)
    if (held === undefined || observation.revision > held.revision) {
      latest.set(observation.date, observation)
    }
  }
  return [...latest.values()]
    .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0))
    .map((o) => ({ date: o.date, value: o.value }))
}
