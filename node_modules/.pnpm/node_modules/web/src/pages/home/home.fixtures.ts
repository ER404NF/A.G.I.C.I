import type { SavedGroupSummary } from '../../services/saved.service'

// M2.22 / M2.28 fixture rows: identity metadata only. NEVER add a price,
// daily %, volume, indicator or P/L here (M2.55) — the type has no field for
// them, and the fixture is only ever shown in DEV builds and tests.
export const POPULATED_FIXTURE_GROUPS: SavedGroupSummary[] = [
  {
    id: 'g-us',
    name: 'US Market',
    instrumentCount: 3,
    preview: [
      {
        instrumentId: 'aapl',
        symbol: 'AAPL',
        displayName: 'Apple Inc.',
        assetClass: 'equity',
      },
      {
        instrumentId: 'nvda',
        symbol: 'NVDA',
        displayName: 'NVIDIA Corporation',
        assetClass: 'equity',
      },
      {
        instrumentId: 'spy',
        symbol: 'SPY',
        displayName: 'SPDR S&P 500 ETF Trust',
        assetClass: 'etf',
      },
    ],
  },
  {
    id: 'g-fx',
    name: 'Forex',
    instrumentCount: 2,
    preview: [
      {
        instrumentId: 'eurusd',
        symbol: 'EUR/USD',
        displayName: 'Euro / US Dollar',
        assetClass: 'fx',
      },
      {
        instrumentId: 'gbpusd',
        symbol: 'GBP/USD',
        displayName: 'British Pound / US Dollar',
        assetClass: 'fx',
      },
    ],
  },
  {
    id: 'g-vip',
    name: 'Very Important',
    instrumentCount: 1,
    preview: [
      {
        instrumentId: 'btcusd',
        symbol: 'BTC-USD',
        displayName: 'Bitcoin / US Dollar',
        assetClass: 'crypto',
      },
    ],
  },
]

// M2.100 overflow fixtures: 80-char display name, 100-char group name.
export const LONG_NAME_FIXTURE_GROUPS: SavedGroupSummary[] = [
  {
    id: 'g-long',
    name: 'A watchlist group whose name is deliberately one hundred characters long to test wrapping!!',
    instrumentCount: 1,
    preview: [
      {
        instrumentId: 'long-1',
        symbol: 'LONGNAME',
        displayName:
          'An instrument display name that is deliberately eighty characters long, for tests',
        assetClass: 'other',
      },
    ],
  },
]

// M2.96 recommended preview limits.
export const HOME_MAX_GROUPS = 3
export const HOME_MAX_ROWS_PER_GROUP = 5
