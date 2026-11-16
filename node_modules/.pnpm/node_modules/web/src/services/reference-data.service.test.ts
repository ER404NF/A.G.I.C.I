import { describe, expect, it } from 'vitest'
import { mockApi } from '../test/mock-api'
import { fetchReferenceObservations, fetchReferenceSeries } from './reference-data.service'

const SERIES = {
  series_id: '11111111-1111-4111-8111-111111111111',
  provider_id: 'ecb',
  series_key: 'EUR_USD',
  display_name: 'EUR/USD (ECB reference rate)',
  semantic_kind: 'REFERENCE',
  frequency: 'DAILY',
  unit: 'USD per EUR',
  quality: 'OFFICIAL_REFERENCE',
}

describe('reference data service (05-B9)', () => {
  it('lists the series with the identifiers the chart needs', async () => {
    mockApi({
      'GET /api/v1/reference-data/series': { status: 200, body: { series: [SERIES] } },
    })
    expect(await fetchReferenceSeries()).toEqual([
      {
        seriesId: SERIES.series_id,
        providerId: 'ecb',
        seriesKey: 'EUR_USD',
        displayName: 'EUR/USD (ECB reference rate)',
        quality: 'OFFICIAL_REFERENCE',
      },
    ])
  })

  it('keeps each observation by its date with the exact value string and revision', async () => {
    const calls = mockApi({
      [`GET /api/v1/reference-data/series/${SERIES.series_id}/observations`]: {
        status: 200,
        body: {
          series: SERIES,
          observations: [
            {
              observation_date: '2026-09-09',
              value: '1.172300',
              revision: 2,
              first_seen_at: '2026-09-09T15:00:00Z',
              last_seen_at: '2026-09-10T15:00:00Z',
              source_available_at: null,
              quality: 'OFFICIAL_REFERENCE',
            },
          ],
          note: 'Dated reference values, not market prices.',
        },
      },
    })
    const result = await fetchReferenceObservations(SERIES.series_id)
    expect(calls[0]!.method).toBe('GET')
    expect(result.observations).toEqual([
      { date: '2026-09-09', value: '1.172300', revision: 2, quality: 'OFFICIAL_REFERENCE' },
    ])
    expect(result.series.seriesKey).toBe('EUR_USD')
    expect(result.note).toBe('Dated reference values, not market prices.')
  })

  it('a failing server is an error, not an empty series', async () => {
    mockApi({
      'GET /api/v1/reference-data/series': {
        status: 500,
        body: { error: { code: 'INTERNAL_ERROR', message: 'x' } },
      },
    })
    await expect(fetchReferenceSeries()).rejects.toMatchObject({
      error: { code: 'INTERNAL_ERROR' },
    })
  })
})
