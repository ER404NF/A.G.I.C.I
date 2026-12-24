import type { EventKind, Evidence } from '../../services/exposure.service'

export const KINDS: Record<EventKind, string> = {
  EARTHQUAKE: 'Earthquake',
  WEATHER_ALERT: 'Weather alert',
  STORM: 'Storm',
}

export const EVIDENCE: Record<Evidence, { short: string; long: string }> = {
  OBSERVED: { short: 'Observed', long: 'This app saved it when it was published.' },
  RECONSTRUCTED: {
    short: 'Reconstructed',
    long: 'Rebuilt from today’s copy of an older record. It may differ from what could be seen then.',
  },
}

export const REASONS: Record<string, string> = {
  SAME_NAME: 'Same name',
  SIMILAR_SPELLING: 'Similar spelling: check it',
  STARTS_ALIKE: 'Starts alike, may be another company',
}

export const OWNER_NOTES: Record<string, string> = {
  NONE_GIVEN: 'EPA lists no owner',
  SHARE_UNREADABLE: 'a share is missing in EPA’s record',
  SHARES_NOT_100: 'EPA’s shares do not add up to 100%',
}

export function valueLabel(kind: EventKind): string {
  if (kind === 'EARTHQUAKE') return 'Shaking'
  return kind === 'STORM' ? 'Wind, at least' : 'Affected'
}

export function valueText(kind: EventKind, value: number | null): string {
  if (value === null) return 'Inside the area'
  return kind === 'EARTHQUAKE' ? value.toFixed(1) : `${value} knots`
}

// Shaking is on the Modified Mercalli scale; the words are USGS's own for each step.
export const MINIMUMS: Partial<Record<EventKind, [number, string][]>> = {
  EARTHQUAKE: [
    [0, 'Everything in the mapped area'],
    [3, '3 or more (weak)'],
    [4, '4 or more (light)'],
    [5, '5 or more (moderate)'],
    [6, '6 or more (strong)'],
    [7, '7 or more (very strong)'],
  ],
  STORM: [
    [34, '34 knots or more'],
    [50, '50 knots or more'],
    [64, '64 knots or more (hurricane force)'],
  ],
}
