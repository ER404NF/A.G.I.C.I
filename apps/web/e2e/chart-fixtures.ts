// Fixed chart data for the browser tests that must not depend on a database, a provider or the clock
// (M5.135, ACC 175): the same bars come out every time, from a tiny generator with a fixed seed.
import type { Page, WebSocketRoute } from '@playwright/test'

export const NS = 1_000_000_000n
// 2026-03-09T20:00:00Z: a fixed "now" for the whole page
export const FIXED_NOW = Date.UTC(2026, 2, 9, 20, 0, 0)

export const OWNER = {
  id: '00000000-0000-4000-8000-000000000001',
  email: 'owner@example.com',
  is_owner: true,
}

export interface FixtureBar {
  bar_start_ns: string
  bar_end_ns: string
  open: string
  high: string
  low: string
  close: string
  volume: string
  vwap: null
  trade_count: null
  session_kind: string
  revision: number
  settlement_state: string
  aggregation_origin: string
}

// A small, repeatable pseudo-random walk (no Math.random anywhere).
export function makeBars(options: {
  count: number
  timeframeSeconds: number
  endSeconds: number
  start: number
  sessionKind?: string
  skip?: (index: number) => boolean
}): FixtureBar[] {
  let seed = 1234567
  const next = (): number => {
    seed = (seed * 1103515245 + 12345) % 2147483648
    return seed / 2147483648
  }
  const bars: FixtureBar[] = []
  let price = options.start
  for (let index = 0; index < options.count; index += 1) {
    const open = price
    const close = Math.max(1, open + (next() - 0.5) * open * 0.01)
    const high = Math.max(open, close) + next() * open * 0.003
    const low = Math.min(open, close) - next() * open * 0.003
    price = close
    if (options.skip?.(index)) continue
    const startSeconds = options.endSeconds - (options.count - index) * options.timeframeSeconds
    const startNs = BigInt(startSeconds) * NS
    bars.push({
      bar_start_ns: startNs.toString(),
      bar_end_ns: (startNs + BigInt(options.timeframeSeconds) * NS).toString(),
      open: open.toFixed(2),
      high: high.toFixed(2),
      low: low.toFixed(2),
      close: close.toFixed(2),
      volume: (100 + Math.floor(next() * 900)).toString(),
      vwap: null,
      trade_count: null,
      session_kind: options.sessionKind ?? 'CONTINUOUS_24_7',
      revision: 1,
      settlement_state: 'SETTLED_BY_POLICY',
      aggregation_origin: 'PROVIDER_NATIVE',
    })
  }
  return bars
}

const CAPABILITIES = { capabilities: [] }

export interface ChartScenario {
  instrumentId: string
  symbol: string
  name: string
  instrumentType: string
  status?: string
  venue: { mic: string; name: string; country_code: string } | null
  source: { provider_id: string; feed_id: string; quality: string }
  freshness: { freshness: string; age_seconds: number | null; reason: string }
  timeframeSeconds: number
  bars: FixtureBar[]
  gaps?: { start_ns: string; end_ns: string; reason: string; status: string }[]
  // reference series: observations instead of bars
  referenceSeries?: { key: string; observations: { date: string; value: string }[] }
  intradayHistoryDays?: number | null
  // answered, once, to a request for history older than `bars` (the 1,000-bar prepend benchmark)
  olderBars?: FixtureBar[]
}

export interface MockOptions {
  // handles the market-data socket; by default it stays open and silent
  onMarketSocket?: (socket: WebSocketRoute) => void
  onSystemSocket?: (socket: WebSocketRoute) => void
  // The clock is fixed so the page never shows "now". A benchmark turns this off: the test runner's
  // fixed clock also replaces the browser's own performance timeline, which it must measure with.
  fixedClock?: boolean
}

function detail(s: ChartScenario): Record<string, unknown> {
  return {
    instrument_id: s.instrumentId,
    symbol: s.symbol,
    name: s.name,
    instrument_type: s.instrumentType,
    status: s.status ?? 'ACTIVE',
    test_instrument: false,
    currency: null,
    venue: s.venue === null ? null : { ...s.venue, lifecycle_status: 'ACTIVE' },
    aliases: [],
    identifiers: [],
    issuers: [],
    providers: [],
    provenance: {
      classification_source: 'name_rule',
      classification_confidence: 0.9,
      first_seen_at: '2026-01-01T00:00:00Z',
      sources: [],
    },
    redirected_from: null,
    warnings: [],
  }
}

// Every request the instrument page makes is answered here; nothing reaches a server.
export async function mockChartApi(
  page: Page,
  scenario: ChartScenario,
  options: MockOptions = {},
): Promise<void> {
  if (options.fixedClock !== false) await page.clock.setFixedTime(FIXED_NOW)
  await page.routeWebSocket('**/ws/**', (socket) => {
    if (socket.url().includes('/ws/market-data')) options.onMarketSocket?.(socket)
    if (socket.url().includes('/ws/system')) options.onSystemSocket?.(socket)
  }) // by default sockets stay open and silent
  const json = (body: unknown) => ({ status: 200, json: body })
  await page.route('**/api/v1/auth/me', (route) => route.fulfill(json(OWNER)))
  await page.route('**/api/v1/meta/capabilities', (route) => route.fulfill(json(CAPABILITIES)))
  // the installed app's setup state, as a development checkout reports it
  await page.route('**/api/v1/setup', (route) =>
    route.fulfill({ status: 200, json: { needs_action: 0, items: [] } }),
  )
  await page.route('**/api/v1/setup/keys', (route) =>
    route.fulfill({ status: 200, json: { desktop: false, items: [] } }),
  )
  await page.route('**/api/v1/ai/status', (route) =>
    route.fulfill(json({ configured: false, model: null })),
  )
  await page.route('**/api/v1/watchlists', (route) => route.fulfill(json({ watchlists: [] })))
  await page.route(`**/api/v1/instruments/${scenario.instrumentId}`, (route) =>
    route.fulfill(json(detail(scenario))),
  )
  await page.route(`**/api/v1/instruments/${scenario.instrumentId}/events*`, (route) =>
    route.fulfill(json({ events: [], next_cursor: null, as_of: null })),
  )
  await page.route('**/api/v1/instruments/*/evidence*', (route) =>
    route.fulfill(json({ items: [] })),
  )
  await page.route('**/api/v1/fundamentals/**', (route) => route.fulfill(json({ items: [] })))
  await page.route('**/api/v1/drawings*', (route) => route.fulfill(json({ drawings: [] })))
  await page.route('**/api/v1/indicators/registry', (route) =>
    route.fulfill(json({ indicators: [] })),
  )
  await page.route('**/api/v1/chart-indicator-layouts*', (route) =>
    route.fulfill(
      json({
        layouts: [
          {
            layout_id: 'L1',
            name: 'Default Analysis',
            is_default: true,
            version: 1,
            instances: [],
          },
        ],
      }),
    ),
  )
  await page.route('**/api/v1/market-data/sources', (route) =>
    route.fulfill(
      json({
        deployment_mode: 'PERSONAL',
        sources: [
          {
            provider_id: scenario.source.provider_id,
            quality: scenario.source.quality,
            enabled: true,
            configured: true,
            allowed_purposes: [],
            allowed_deployment_modes: [],
            limits: {
              coverage: 'x',
              max_live_symbols: null,
              history_start: null,
              historical_requests_per_minute: null,
              recent_history_restriction_minutes: null,
              intraday_history_days: scenario.intradayHistoryDays ?? null,
              max_candles_per_request: null,
              consolidated: false,
              official: false,
            },
          },
        ],
      }),
    ),
  )
  await page.route('**/api/v1/market-data/latest*', (route) =>
    route.fulfill(
      json({
        items: [
          {
            instrument_id: scenario.instrumentId,
            source: scenario.source,
            unavailable_reason: null,
            freshness: scenario.freshness.freshness,
            age_seconds: scenario.freshness.age_seconds,
            freshness_reason: scenario.freshness.reason,
            quote: null,
            trade: null,
            bar: null,
          },
        ],
      }),
    ),
  )
  let olderServed = false
  await page.route('**/api/v1/market-data/bars*', (route) => {
    // history older than the held bars is the one extra page; anything else is the fixed set
    const first = scenario.bars[0]
    const end = new URL(route.request().url()).searchParams.get('end')
    const older =
      scenario.olderBars !== undefined &&
      !olderServed &&
      first !== undefined &&
      end !== null &&
      BigInt(Date.parse(end)) * 1_000_000n <= BigInt(first.bar_start_ns) + 1_000_000_000n
    if (older) olderServed = true
    const bars = older ? scenario.olderBars! : scenario.bars
    route.fulfill(
      json({
        instrument_id: scenario.instrumentId,
        timeframe_seconds: scenario.timeframeSeconds,
        source: scenario.source,
        unavailable_reason: null,
        requested_provider: null,
        fallback_reason: null,
        quality_changed: false,
        coverage: {
          complete: (scenario.gaps ?? []).length === 0,
          covered: [],
          gaps: scenario.gaps ?? [],
        },
        truncated: false,
        excluded_unknown_session: 0,
        bars,
      }),
    )
  })
  if (scenario.referenceSeries !== undefined) {
    const series = {
      series_id: 'S1',
      provider_id: 'ecb',
      series_key: scenario.referenceSeries.key,
      display_name: `${scenario.symbol} (ECB reference rate)`,
      semantic_kind: 'REFERENCE',
      frequency: 'DAILY',
      unit: 'USD per EUR',
      quality: 'OFFICIAL_REFERENCE',
    }
    await page.route('**/api/v1/reference-data/series', (route) =>
      route.fulfill(json({ series: [series] })),
    )
    await page.route('**/api/v1/reference-data/series/S1/observations*', (route) =>
      route.fulfill(
        json({
          series,
          observations: scenario.referenceSeries!.observations.map((o) => ({
            observation_date: o.date,
            value: o.value,
            revision: 1,
            first_seen_at: '2026-03-09T00:00:00Z',
            last_seen_at: '2026-03-09T00:00:00Z',
            source_available_at: null,
            quality: 'OFFICIAL_REFERENCE',
          })),
          note: 'Dated reference values, not market prices: not usable as an execution or live price.',
        }),
      ),
    )
  }
}
