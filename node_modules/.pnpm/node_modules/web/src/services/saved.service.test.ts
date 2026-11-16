import { beforeEach, describe, expect, it } from 'vitest'
import { assetClassOf, fetchHomeSavedState, setFixtureModeForTests } from './saved.service'
import { mockApi } from '../test/mock-api'

const summary = (id: string, name: string, count: number) => ({
  watchlist_id: id,
  name,
  position: 1024,
  version: 2,
  item_count: count,
  created_at: '2026-09-21T09:00:00Z',
  updated_at: '2026-09-21T09:00:00Z',
})

const item = (id: string, symbol: string, type: string, status = 'ACTIVE') => ({
  watchlist_item_id: `wi-${id}`,
  instrument_id: id,
  position: 1024,
  note: null,
  added_at: '2026-09-21T09:00:00Z',
  symbol,
  name: `${symbol} Inc.`,
  instrument_type: type,
  market_mic: 'XNAS',
  lifecycle_status: status,
})

beforeEach(() => setFixtureModeForTests('live'))

describe('assetClassOf', () => {
  it.each([
    ['EQUITY_COMMON', 'equity'],
    ['ADR', 'equity'],
    ['ETF', 'etf'],
    ['FX_REFERENCE_PAIR', 'fx'],
    ['CRYPTO_SPOT_PAIR', 'crypto'],
    ['MUTUAL_FUND', 'fund'],
    ['TREASURY_NOTE', 'bond'],
    ['CORPORATE_BOND', 'bond'],
    ['WARRANT', 'other'],
    ['UNKNOWN', 'other'],
  ])('%s -> %s', (type, expected) => {
    expect(assetClassOf(type)).toBe(expected)
  })
})

describe('fetchHomeSavedState (live)', () => {
  it('no watchlists is the empty state', async () => {
    mockApi({ 'GET /api/v1/watchlists': { status: 200, body: { watchlists: [] } } })
    expect(await fetchHomeSavedState()).toEqual({ kind: 'empty' })
  })

  it('lists that hold nothing are still the empty state', async () => {
    mockApi({
      'GET /api/v1/watchlists': { status: 200, body: { watchlists: [summary('w1', 'Empty', 0)] } },
      'GET /api/v1/watchlists/w1': {
        status: 200,
        body: { ...summary('w1', 'Empty', 0), items: [] },
      },
    })
    expect(await fetchHomeSavedState()).toEqual({ kind: 'empty' })
  })

  it('maps real watchlists to identity-only previews (max 5 rows), keeping lifecycle status', async () => {
    const items = ['AAPL', 'MSFT', 'IBM', 'KO', 'PEP', 'XOM'].map((s, i) =>
      item(`i${i}`, s, 'EQUITY_COMMON', s === 'IBM' ? 'DELISTED' : 'ACTIVE'),
    )
    mockApi({
      'GET /api/v1/watchlists': {
        status: 200,
        body: { watchlists: [summary('w1', 'US Market', 6), summary('w2', 'Forex', 1)] },
      },
      'GET /api/v1/watchlists/w1': {
        status: 200,
        body: { ...summary('w1', 'US Market', 6), items },
      },
      'GET /api/v1/watchlists/w2': {
        status: 200,
        body: { ...summary('w2', 'Forex', 1), items: [item('f1', 'EUR/USD', 'FX_REFERENCE_PAIR')] },
      },
    })
    const state = await fetchHomeSavedState()
    if (state.kind !== 'populated') throw new Error('expected populated')
    expect(state.groups.map((g) => [g.name, g.instrumentCount])).toEqual([
      ['US Market', 6],
      ['Forex', 1],
    ])
    expect(state.groups[0]?.preview).toHaveLength(5)
    expect(state.groups[0]?.preview[2]).toMatchObject({ symbol: 'IBM', status: 'DELISTED' })
    expect(state.groups[1]?.preview[0]?.assetClass).toBe('fx')
    // identity only: no market-data field can exist on a preview row
    expect(Object.keys(state.groups[0]!.preview[0]!).sort()).toEqual(
      ['assetClass', 'displayName', 'instrumentId', 'status', 'symbol'].sort(),
    )
  })

  it('loads at most 12 lists for the shell but reports the true total', async () => {
    const ids = Array.from({ length: 14 }, (_, i) => `w${i}`)
    const routes: Record<string, { status: number; body: unknown }> = {
      'GET /api/v1/watchlists': {
        status: 200,
        body: { watchlists: ids.map((id) => summary(id, `List ${id}`, 1)) },
      },
    }
    for (const id of ids) {
      routes[`GET /api/v1/watchlists/${id}`] = {
        status: 200,
        body: {
          ...summary(id, `List ${id}`, 1),
          items: [item(`i-${id}`, 'AAPL', 'EQUITY_COMMON')],
        },
      }
    }
    const calls = mockApi(routes)
    const state = await fetchHomeSavedState()
    if (state.kind !== 'populated') throw new Error('expected populated')
    expect(state.groups).toHaveLength(12)
    expect(state.totalGroups).toBe(14)
    expect(calls.filter((c) => c.path !== '/api/v1/watchlists')).toHaveLength(12)
  })

  it('a failing watchlist request rejects so the UI can show an error state', async () => {
    mockApi({
      'GET /api/v1/watchlists': { status: 500, body: { error: { code: 'INTERNAL_ERROR' } } },
    })
    await expect(fetchHomeSavedState()).rejects.toThrow()
  })

  it('a failing detail request rejects too (no half-populated home)', async () => {
    mockApi({
      'GET /api/v1/watchlists': { status: 200, body: { watchlists: [summary('w1', 'A', 1)] } },
      'GET /api/v1/watchlists/w1': { status: 404, body: { error: { code: 'RESOURCE_NOT_FOUND' } } },
    })
    await expect(fetchHomeSavedState()).rejects.toThrow()
  })
})

describe('fixture modes', () => {
  it('the populated fixture never touches the network', async () => {
    const calls = mockApi({})
    setFixtureModeForTests('populated')
    const state = await fetchHomeSavedState()
    expect(state.kind).toBe('populated')
    expect(calls).toHaveLength(0)
  })
})
