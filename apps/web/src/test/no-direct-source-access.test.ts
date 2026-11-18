import { describe, expect, it } from 'vitest'

// M3 tests 116-119: the browser never talks to an instrument source or provider directly
// (all data comes from our own API). Scans the shipped frontend source, not the tests. Browser
// storage as a watchlist authority (test 120) is already enforced by no-web-storage.test.ts.
// Uses Vite's raw glob so it stays inside the browser-typed tsconfig (no node:fs).
const sourceFiles = import.meta.glob('../**/*.{ts,tsx}', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const shipped = Object.entries(sourceFiles).filter(
  ([path]) =>
    !/\.test\.(ts|tsx)$/.test(path) && !path.includes('/test/') && !path.endsWith('schema.d.ts'),
)

// host patterns of the sources M3 ingests (server-side only)
const SOURCES: Record<string, string> = {
  SEC: 'sec\\.gov',
  Nasdaq: 'nasdaqtrader|nasdaq\\.com',
  Alpaca: 'alpaca\\.markets',
  KAP: 'kap\\.org\\.tr',
  Coinbase: 'coinbase\\.com',
  ECB: 'ecb\\.europa\\.eu',
  Treasury: 'treasurydirect|fiscaldata',
}

describe('frontend never reaches a source directly', () => {
  it('scans a meaningful amount of code', () => {
    expect(shipped.length).toBeGreaterThan(50)
  })

  for (const [name, hosts] of Object.entries(SOURCES)) {
    it(`no direct ${name} URL in frontend code`, () => {
      // a provider NAME may appear as a label for data from our own API; a URL/host never
      const url = new RegExp('https?://[^\\s\'"`]*(' + hosts + ')', 'i')
      const hits = shipped.filter(([, text]) => url.test(text)).map(([path]) => path)
      expect(hits).toEqual([])
    })
  }

  it('all network access goes through the one configured API client', () => {
    const offenders = shipped
      .filter(([path]) => !/\/api\//.test(path))
      .filter(([, text]) => /\bfetch\(|XMLHttpRequest|new WebSocket\(|axios/.test(text))
      .map(([path]) => path)
    expect(offenders).toEqual([])
  })
})
