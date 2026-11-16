import { describe, expect, it } from 'vitest'
import type {
  ReferenceObservation,
  ReferenceSeriesInfo,
} from '../../../services/reference-data.service'
import { findSeries, observationsToPoints, referenceLinkFor } from './reference-series'

const series = (providerId: string, seriesKey: string): ReferenceSeriesInfo => ({
  seriesId: `${providerId}:${seriesKey}`,
  providerId,
  seriesKey,
  displayName: seriesKey,
  quality: 'OFFICIAL_REFERENCE',
})

const obs = (date: string, value: string, revision = 1): ReferenceObservation => ({
  date,
  value,
  revision,
  quality: 'OFFICIAL_REFERENCE',
})

describe('which series belongs to an instrument (05-B9)', () => {
  it('an ECB pair EUR/USD is the series EUR_USD of the ECB', () => {
    expect(referenceLinkFor('FX_REFERENCE_PAIR', 'EUR/USD')).toEqual({
      providerId: 'ecb',
      seriesKey: 'EUR_USD',
    })
    expect(referenceLinkFor('FX_REFERENCE_PAIR', 'EUR/TRY')?.seriesKey).toBe('EUR_TRY')
  })

  it.each([
    ['FX_REFERENCE_PAIR', 'USD/EUR'],
    ['FX_REFERENCE_PAIR', 'EUR/usd'],
    ['FX_REFERENCE_PAIR', 'EUR/USDX'],
    ['FX_REFERENCE_PAIR', 'EURUSD'],
    ['FX_REFERENCE_PAIR', ''],
    ['TREASURY_NOTE', 'EUR/USD'],
    ['EQUITY_COMMON', 'EUR/USD'],
  ])('%s %s is not linked to a series, and nothing is guessed', (type, symbol) => {
    expect(referenceLinkFor(type, symbol)).toBeNull()
  })

  it('finds the series by provider and key, and not another provider with the same key', () => {
    const list = [series('other', 'EUR_USD'), series('ecb', 'EUR_USD'), series('ecb', 'EUR_JPY')]
    expect(findSeries(list, { providerId: 'ecb', seriesKey: 'EUR_USD' })?.seriesId).toBe(
      'ecb:EUR_USD',
    )
    expect(findSeries(list, { providerId: 'ecb', seriesKey: 'EUR_GBP' })).toBeNull()
    expect(findSeries([], { providerId: 'ecb', seriesKey: 'EUR_USD' })).toBeNull()
  })
})

describe('observations as points (M5.119-M5.122)', () => {
  it('one point per DATE with the exact value string and no time of day', () => {
    expect(observationsToPoints([obs('2026-09-09', '1.1723')])).toEqual([
      { date: '2026-09-09', value: '1.1723' },
    ])
  })

  it('puts the dates in order whatever order they came in', () => {
    const points = observationsToPoints([
      obs('2026-09-10', '1.2'),
      obs('2026-09-08', '1.0'),
      obs('2026-09-09', '1.1'),
    ])
    expect(points.map((p) => p.date)).toEqual(['2026-09-08', '2026-09-09', '2026-09-10'])
  })

  it('draws the latest revision of a date, wherever it sits in the list', () => {
    const points = observationsToPoints([
      obs('2026-09-09', '1.20', 2),
      obs('2026-09-09', '1.10', 1),
      obs('2026-09-09', '1.30', 3),
      obs('2026-09-09', '1.25', 2),
    ])
    expect(points).toEqual([{ date: '2026-09-09', value: '1.30' }])
  })

  it('no observations, no points', () => {
    expect(observationsToPoints([])).toEqual([])
  })
})
